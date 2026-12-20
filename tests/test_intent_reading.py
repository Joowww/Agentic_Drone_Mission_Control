"""Deterministic reading of a request: negated returns and conflicting vehicle counts."""
import pytest

from mission_control.planning.scenario import parse_intent


@pytest.mark.parametrize("text,expected", [
    ("Que no vuelvan al origen.", False),
    ("Sin volver al origen.", False),
    ("Los dos drones vuelven al origen.", True),
    ("Sense tornar a l'origen.", False),
])
def test_return_to_start(text, expected):
    assert parse_intent(text).return_to_start is expected


def test_two_different_drone_counts_are_a_contradiction():
    intent = parse_intent("Inspecciona la zona con dos drones y dos sectores aéreos. Usa solo un dron.")
    assert intent.contradictions == ["drones: the text gives [1, 2]"]


@pytest.mark.parametrize("text", [
    "Planifica con dos drones y un rover; los dos drones salen primero.",
    "Plan with two drones; a drone flies first.",
])
def test_the_same_count_twice_or_an_article_is_not_a_contradiction(text):
    assert parse_intent(text).contradictions == []
