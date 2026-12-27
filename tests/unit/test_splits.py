from collections import Counter

from querydatabase.datagen.splits import assign, leakage_report, template_hash


def test_assignment_is_seeded_and_sized() -> None:
    splits = assign(2026)
    assert splits == assign(2026)
    synthetic = Counter(v for k, v in splits.items() if k.startswith("syn_"))
    assert synthetic == {"train": 18, "validation": 3, "test": 3}
    assert splits["tpch_sf1"] == "train"
    assert splits["job"] == splits["stackexchange"] == "test"
    assert assign(2026) != assign(7)


def test_template_hash_ignores_literals_only() -> None:
    a = template_hash("SELECT * FROM t WHERE a = 1 AND b = 'x'")
    assert a == template_hash("select *   from t where a = 42 and b = 'other'")
    assert a != template_hash("SELECT * FROM t WHERE a = 1 AND c = 'x'")


SPLITS = {"s1": "train", "s2": "test", "s3": "train"}


def test_leakage_passes_on_clean_data() -> None:
    report = leakage_report(
        SPLITS,  # type: ignore[arg-type]
        {"s1": {("a", "x"), ("a", "y")}, "s2": {("b", "x")}},
        [("s1", "SELECT * FROM a WHERE x = 1"), ("s2", "SELECT * FROM b WHERE x = 1")],
    )
    assert report["passed"] and report["queries"] == 2


def test_leakage_flags_shared_template_unknown_schema_and_lookalikes() -> None:
    same = "SELECT * FROM a WHERE x = {}"
    report = leakage_report(
        SPLITS,  # type: ignore[arg-type]
        {"s1": {("a", "x"), ("a", "y")}, "s2": {("a", "x"), ("a", "y")}, "s3": set()},
        [("s1", same.format(1)), ("s2", same.format(2)), ("nope", "SELECT 1")],
    )
    assert not report["passed"]
    assert report["templates_in_several_splits"] == 1
    assert report["schemas_without_split"] == ["nope"]
    assert report["similar_schemas_across_splits"][0]["schemas"] == ["s1", "s2"]
