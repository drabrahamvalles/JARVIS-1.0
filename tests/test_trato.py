from app import trato


def test_address_varies_between_three_forms(monkeypatch):
    monkeypatch.setattr(trato, "FIJO", None)
    seen = {trato.forma() for _ in range(300)}
    assert seen == {"doctor", "Dr. Valles", "señor"}
    starts = {trato.inicio() for _ in range(300)}
    assert starts == {"Doctor", "Dr. Valles", "Señor"}


def test_tests_use_a_fixed_form():
    assert trato.forma() == "doctor" and trato.inicio() == "Doctor"
