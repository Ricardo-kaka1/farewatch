"""Read the visible rows on a Fliggy one-way results page."""
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

BASE = "https://sjipiao.fliggy.com/homeow/trip_flight_search.htm"

# Fliggy searches cities. A specific airport in these cities needs a card-level filter.
AIRPORTS = {
    "PVG": ("SHA", "浦东"), "SHA": ("SHA", "虹桥"),
    "PEK": ("BJS", "首都"), "PKX": ("BJS", "大兴"),
    "TFU": ("CTU", "天府"), "CTU": ("CTU", "双流"),
}


class SearchResultError(ValueError):
    """A reason from the search results that can be shown to the traveler."""


def city_code(airport):
    return AIRPORTS.get(airport, (airport, None))[0]


def search_url(config, day):
    return BASE + "?" + urlencode(dict(tripType=0, depCity=city_code(config["origin"]),
        arrCity=city_code(config["destination"]), depDate=day))


def matches_airports(card, config):
    for end, label in (("origin", "出发机场"), ("destination", "到达机场")):
        airport = AIRPORTS.get(config[end])
        if airport:
            names = [value for key, value in card["fields"] if key == label]
            if not names:
                raise SearchResultError("飞猪未标明行程的" + label + "，暂时无法核对指定机场")
            endpoint = names[0] if end == "origin" else names[-1]
            if airport[1] not in endpoint:
                return False
    return True


def local_stamp(label, day, previous=None):
    clock = re.search(r"(\d{1,2}:\d{2})", label)
    if not clock:
        raise ValueError("缺少起降时刻")
    event_day = date.fromisoformat(day)
    month_day = re.search(r"(\d{1,2})月(\d{1,2})日", label)
    if month_day:
        month, number = map(int, month_day.groups())
        event_day = date(event_day.year + int(month < event_day.month), month, number)
    else:
        offset = re.search(r"(?:第(\d+)天|\+(\d+)天?)", label)
        if offset:
            event_day += timedelta(days=int(offset[1])-1 if offset[1] else int(offset[2]))
    stamp = datetime.combine(event_day, datetime.strptime(clock[1], "%H:%M").time())
    if previous and stamp < previous and not month_day:
        stamp += timedelta(days=1)
    return stamp


def parse_card(card, day):
    fields = card["fields"]
    def values(label):
        return [x for x, _ in fields if re.match(r"^(?:第[一二三四五六七八九十\d]+程)?" + label, x)]
    codes = []
    for label in values("航班号"):
        hit = re.search(r"([A-Z0-9]{2}\d{3,4}[A-Z]?)$", label.strip())
        if not hit:
            raise ValueError("航班号格式变化")
        codes.append(hit[1])
    def times(label):
        times_by_leg = []
        for field in values(label):
            if re.search(r"\d{1,2}:\d{2}", field):
                times_by_leg.append(field)
            elif times_by_leg and re.search(r"第\d+天", field):
                times_by_leg[-1] += " " + field
            else:
                raise ValueError("起降时刻格式变化")
        return times_by_leg

    departures, arrivals = times("起飞时间"), times("到达时间")
    if not codes or len(codes) != len(departures) or len(codes) != len(arrivals):
        raise ValueError("航段信息不完整")
    legs = []
    previous = None
    for number, start, end in zip(codes, departures, arrivals):
        dep = local_stamp(start, day, previous)
        arr = local_stamp(end, day, dep)
        legs.append({"number":number, "dep":dep.isoformat(timespec="minutes"),
                     "arr":arr.isoformat(timespec="minutes")})
        previous = arr
    prices = [int(m[1]) for x, _ in fields if (m := re.fullmatch(r"票价(\d+)元", x))]
    if not prices or min(prices) <= 0 or legs[0]["dep"][:10] != day:
        raise ValueError("报价或出发日期无效")
    fee = re.search(r"[¥￥]\s*(\d+)\s*机建燃油", card["text"])
    via = [v.removesuffix("中转") for k,v in fields if k == "中转城市信息"]
    stop_info = " ".join(v for k,v in fields if "经停" in k)
    stop = any("经停" in k for k,_ in fields)
    city = re.search(r"经停(?:城市|地)?[：:\s]+([\u4e00-\u9fff]{2,8})(?:机场|\s|$)",
                     stop_info + "\n" + card["text"])
    return {"id":"+".join(codes), "legs":legs, "fare":min(prices),
            "fee":int(fee[1]) if fee else None, "via":via,
            "kind":"中转" if len(codes)>1 else "经停" if stop else "直飞",
            "stop":city[1] if city else None,
            "ports":[v for k,v in fields if k in ("出发机场","到达机场")]}


CARDS = """els => els.filter(e => e.getClientRects().length).map(e => ({
    fields: Array.from(e.querySelectorAll('[aria-label]'), n =>
        [n.getAttribute('aria-label').trim(), (n.innerText || n.textContent || '').trim()]),
    text: e.innerText
}))"""


def fetch(browser, config, day):
    page = browser.new_page(locale="zh-CN", timezone_id="Asia/Shanghai")
    try:
        page.goto(search_url(config, day), wait_until="domcontentloaded", timeout=60000)
        cards = page.locator("#J_FlightListBox > .J_FlightItem")
        price = page.locator('#J_FlightListBox [aria-label^="票价"]').first
        invalid_city = page.get_by_text("出发城市三字码或到达城市三字码查不到城市信息",exact=False)
        price.or_(invalid_city).first.wait_for(timeout=45000)
        if invalid_city.first.is_visible():
            raise SearchResultError("飞猪未识别出发地或目的地，请检查城市或机场代码")
        form = page.locator("#J_NeSearch")
        for key, value in [("depCity",city_code(config["origin"])), ("arrCity",city_code(config["destination"])),
                           ("depDate",day)]:
            if form.locator(f'input[name="{key}"]').first.input_value() != value:
                raise ValueError("搜索表单与查询条件不符")
        if not page.get_by_text("最低价格（不含税费）",exact=True).first.is_visible():
            raise ValueError("价格口径发生变化")
        rows = {}
        for _ in range(100):
            for card in cards.evaluate_all(CARDS):
                if not matches_airports(card,config):
                    continue
                row = parse_card(card, day)
                signature = (row["id"],row["legs"][0]["dep"],row["legs"][-1]["arr"],
                             tuple(row["via"]),row["fare"],row["fee"])
                rows[signature] = row
            at_end = page.evaluate("""() => {
                const list = document.querySelector('#J_FlightListBox');
                if (list.getBoundingClientRect().bottom <= innerHeight + 2) return true;
                window.scrollBy(0, innerHeight * .85);
                return false;
            }""")
            if at_end:
                break
            page.wait_for_timeout(150)
        else:
            raise ValueError("未能读取到列表末尾")
        if not rows:
            raise SearchResultError("飞猪本轮未列出符合所选机场的行程")
        return sorted(rows.values(), key=lambda r:(r["fare"],r["id"]))
    finally:
        page.close()
