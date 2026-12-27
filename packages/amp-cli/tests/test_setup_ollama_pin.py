"""The Ollama that ``./setup --upstream ollama`` installs (ticket #173): its archive, its pin and
how it is unpacked. CI has no GPU and never runs that step, so nothing else would notice."""

import hashlib
import io
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

#: What installing touches besides the archive.
STUBS = ("sudo", "systemctl", "useradd", "usermod", "userdel", "groupdel", "getent", "id")
CURL = """#!/bin/bash
while [ $# -gt 1 ]; do [ "$1" = --output ] && cp "$ARCHIVE" "$2"; shift; done
echo "$1" >"$ARCHIVE.url"
"""


def pins() -> dict[str, str]:
    lines = (ROOT / "deploy" / "pins.env").read_text().splitlines()
    pairs = (line.split("=", 1) for line in lines if line.startswith("OLLAMA_"))
    return {name: value.strip('"') for name, value in pairs}


def test_the_checksum_is_the_one_of_the_pinned_version() -> None:
    """Renovate raises the version alone; this fails until the checksum has followed."""
    pinned = pins()

    assert pinned["OLLAMA_SHA256_VERSION"] == pinned["OLLAMA_VERSION"], (
        "put the SHA-256 of the new release's archive into deploy/pins.env"
    )
    assert len(bytes.fromhex(pinned["OLLAMA_SHA256"])) == hashlib.sha256().digest_size


class Host:
    """A host without Ollama. The archive is a plain tar, and its ``zstd`` changes nothing, so
    that the test needs no zstd."""

    def __init__(self, root: Path, *, zstd: bool = True) -> None:
        self.root = root
        self.prefix = root / "prefix"
        self.archive = root / "archive"
        self._bin = root / "bin"
        self.prefix.mkdir()
        self._bin.mkdir()
        with tarfile.open(self.archive, "w") as archive:
            for name in ("bin/ollama", "lib/ollama/libggml.so"):
                archive.addfile(tarfile.TarInfo(name), io.BytesIO())
        for name in STUBS:
            self._put(name, "#!/bin/sh\nexit 0\n")
        self._put("sudo", '#!/bin/bash\n[ "$1" = -n ] && shift\nexec "$@"\n')
        self._put("curl", CURL)
        self._put("nvidia-smi", "#!/bin/sh\necho 'NVIDIA GeForce RTX 5080, 16303'\n")
        if zstd:
            self._put("zstd", "#!/bin/sh\nexec cat\n")
        # Only what the scripts need, so that a zstd of this machine is not found.
        for name in ("bash", "sh", "cat", "cp", "tar", "sha256sum", "mktemp", "rm", "tee",
                     "touch", "dirname", "env", "mkdir", "head"):  # fmt: skip
            (self._bin / name).symlink_to(f"/usr/bin/{name}")

    def _put(self, name: str, text: str) -> None:
        (self._bin / name).write_text(text)
        (self._bin / name).chmod(0o755)

    def run(self, function: str) -> subprocess.CompletedProcess[str]:
        script = f"""set -euo pipefail; AMP_ROOT=$1
            . "$1/deploy/lib.sh"; . "$1/deploy/ollama.sh"
            AMP_OLLAMA_PREFIX={self.prefix} AMP_OLLAMA_UNIT={self.root}/unit
            AMP_OLLAMA_HOME={self.root}/ollama-home AMP_OLLAMA_DROPIN={self.root}/unit.d/amp.conf
            OLLAMA_SHA256={hashlib.sha256(self.archive.read_bytes()).hexdigest()}
            mkdir -p "$AMP_STATE_DIR"; {function}"""
        return subprocess.run(  # noqa: S603
            ["/bin/bash", "-c", script, "setup", str(ROOT)],
            env={
                "PATH": str(self._bin),
                "HOME": str(self.root),
                "AMP_STATE_DIR": str(self.root / "state"),
                "ARCHIVE": str(self.archive),
            },
            check=False,
            capture_output=True,
            text=True,
        )

    def installed(self) -> list[str]:
        found = (path for path in self.prefix.rglob("*") if path.is_file())
        return sorted(str(path.relative_to(self.prefix)) for path in found)


def test_the_archive_of_the_pinned_release_is_fetched_and_unpacked(tmp_path: Path) -> None:
    host = Host(tmp_path)

    done = host.run("amp_ollama_install")

    assert done.returncode == 0, done.stderr
    # The name in the release's sha256sum.txt.
    version = pins()["OLLAMA_VERSION"]
    url = f"https://github.com/ollama/ollama/releases/download/{version}/ollama-linux-amd64.tar.zst"
    assert (tmp_path / "archive.url").read_text().strip() == url
    assert host.installed() == ["bin/ollama", "lib/ollama/libggml.so"]


@pytest.mark.parametrize("zstd", [True, False])
def test_setup_needs_zstd_as_soon_as_ollama_is_chosen(tmp_path: Path, zstd: bool) -> None:
    done = Host(tmp_path, zstd=zstd).run("amp_upstream_choose ollama")

    assert done.returncode == (0 if zstd else 1), done.stderr
    assert ("apt-get install -y zstd" in done.stderr) is not zstd
    assert (tmp_path / "state" / "upstream").exists() is zstd


def test_teardown_removes_all_that_was_unpacked(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.run("amp_ollama_install")

    done = host.run("amp_ollama_teardown; amp_ollama_left")

    assert "Ollama uninstalled" in done.stdout, done.stderr
    assert host.installed() == []


def test_teardown_says_when_something_unpacked_is_left(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.run("amp_ollama_install")

    done = host.run("AMP_OLLAMA_WAS_OURS=1; amp_ollama_left")

    for path in ("bin/ollama", "lib/ollama"):
        assert f"{host.prefix}/{path}\n" in done.stdout
