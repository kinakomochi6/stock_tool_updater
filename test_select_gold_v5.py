from select_gold_v5 import select


def test_candidates():
    data = {str(i): {"★市場区分": str(i % 3)} for i in range(130)}
    args = ({"0"}, {"1"})
    result = select(data, *args)
    assert result == select(dict(reversed(list(data.items()))), *args)
    dev, frozen = [{r["code"] for r in group} for group in result.values()]
    assert len(dev) == len(frozen) == 60
    assert not dev & frozen and "0" in dev and "1" not in frozen
