import re


def validated_quote(soup, symbol):
    """Check the displayed yen price against market cap (million yen) and shares."""
    text = " ".join(soup.stripped_strings)
    if not re.fullmatch(r"[0-9A-Z]{4}\.[TNSF]", symbol):
        return None
    header = re.search(
        rf"[【〖]{re.escape(symbol)}[】〗].{{0,350}}?\s([\d,]+(?:\.\d+)?)\s*前日比", text
    )
    cap = re.search(r"時価総額\s*(?:用語\s*)?([\d,]+)\s*百万円", text)
    shares = re.search(r"発行済株式数\s*(?:用語\s*)?([\d,]+)\s*株", text)
    if not (header and cap and shares):
        return None
    try:
        price, millions, count = (
            convert(match[1].replace(",", ""))
            for convert, match in ((float, header), (int, cap), (int, shares))
        )
        expected = price * count / 1_000_000
    except (ValueError, OverflowError):
        return None
    if not (min(price, millions, count) > 0 and abs(expected - millions) <= 0.5):
        return None
    return price, millions / 100, count
