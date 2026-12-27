"""Which occurrences of a known value are replaced: :mod:`amp_pii_service.known_values`."""

import pytest
from amp_pii_service.known_values import KnownValues
from amp_pii_service.turns import finish

KNOWN = {
    "Jonas": "<1>",
    "Jonas Weber": "<2>",
    "Weber GmbH": "<3>",
    "+49 30 123": "<4>",
    "a.b@example.com": "<5>",
    "Zoë\nKlein": "<6>",
}


@pytest.mark.parametrize(
    ("text", "replaced"),
    [
        ("Jonas and Jonas Weber", "<1> and <2>"),
        ("Jonas Webers Jonas", "<1> Webers <1>"),
        ("Jonas Weber GmbH", "<2> GmbH"),
        ("Jonason, xJonas, Jonas_1", "Jonason, xJonas, Jonas_1"),
        ("(Jonas)\nJonas", "(<1>)\n<1>"),
        ("tel+49 30 123, +49 30 1234", "tel<4>, +49 30 1234"),
        ("x.a.b@example.com.", "x.<5>."),
        ("Zoë\nKlein, Zoë Klein", "<6>, Zoë Klein"),
        ("nobody", "nobody"),
        ("", ""),
    ],
)
def test_the_longest_whole_value_is_replaced(text: str, replaced: str) -> None:
    assert finish(finish(KnownValues.of(KNOWN)).replace(text)) == replaced


def test_without_known_values_a_text_stays_as_it_is() -> None:
    assert finish(finish(KnownValues.of({})).replace("Jonas")) == "Jonas"
