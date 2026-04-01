import json
import ssl
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

import certifi


START975_TEMPLATE_FILE = Path(__file__).with_name("t.txt")
START975_MATCH_KIND_MAP = {
    "今日": 2,
    "赛前": 0,
}
START975_HEADERS_FALLBACK = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
    "cache-control": "no-cache",
    "pragma": "no-cache",
    "referer": "https://www.start975.com/zh-cn/compact/sports/e-sports",
    "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Microsoft Edge";v="146"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"macOS"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/146.0.0.0 Safari/537.36 Edg/146.0.0.0"
    ),
}


def create_ssl_context(verify: bool) -> ssl.SSLContext:
    if verify:
        return ssl.create_default_context(cafile=certifi.where())
    return ssl._create_unverified_context()


def request_json(
    url: str,
    headers: dict[str, str],
    timeout: int = 20,
    verify: bool = True,
    retries: int = 2,
) -> dict[str, Any]:
    last_error = None
    for _ in range(retries):
        try:
            merged_headers = dict(START975_HEADERS_FALLBACK)
            merged_headers.update(headers)
            request = Request(url, headers=merged_headers, method="GET")
            context = create_ssl_context(verify=verify)
            with urlopen(request, timeout=timeout, context=context) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            last_error = exc
    raise last_error


def parse_start975_curl_templates(
    file_path: Path = START975_TEMPLATE_FILE,
) -> dict[int, list[dict[str, Any]]]:
    text = file_path.read_text(encoding="utf-8")
    blocks: list[list[str]] = []
    current_block: list[str] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("curl "):
            if current_block:
                blocks.append(current_block)
            current_block = [line]
            continue
        if current_block:
            current_block.append(line)

    if current_block:
        blocks.append(current_block)

    templates: dict[int, list[dict[str, Any]]] = {}
    for block in blocks:
        url = block[0].split("'")[1]
        match_kind_values = parse_qs(urlsplit(url).query, keep_blank_values=True).get("mk")
        if not match_kind_values:
            continue

        headers: dict[str, str] = {}
        for line in block[1:]:
            if line.startswith("-b '"):
                headers["cookie"] = line.split("'", 2)[1]
                continue
            if line.startswith("-H '"):
                header_content = line.split("'", 2)[1]
                header_name, header_value = header_content.split(":", 1)
                headers[header_name.strip()] = header_value.strip()

        templates.setdefault(int(match_kind_values[0]), []).append(
            {
                "url": url,
                "headers": headers,
            }
        )

    return templates


def build_start975_requests(
    match_kind: int,
    file_path: Path = START975_TEMPLATE_FILE,
) -> list[tuple[str, dict[str, str]]]:
    templates = parse_start975_curl_templates(file_path=file_path)
    if match_kind not in templates:
        raise ValueError(f"未在 {file_path} 中找到 mk={match_kind} 的 Start975 请求模板")
    return [
        (template["url"], dict(template["headers"]))
        for template in templates[match_kind]
    ]


def format_start975_time(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return ""
    return datetime.fromtimestamp(value / 1000).strftime("%Y-%m-%d %H:%M:%S")


def build_period_name(period_key: str) -> str:
    if period_key == "0":
        return ""
    return f"Period {period_key} - "


def build_start975_handicap_odds(
    period_key: str,
    handicap_rows: list[Any],
    home_name: str,
    away_name: str,
) -> list[dict[str, Any]]:
    odds_entries = []
    for row in handicap_rows:
        if not isinstance(row, list) or len(row) < 5:
            continue
        home_line = row[1]
        away_line = row[0]
        home_odds = row[3]
        away_odds = row[4]
        market_name = f"{build_period_name(period_key)}让分"
        market_short_name = f"{build_period_name(period_key)}Handicap".strip()
        if home_odds not in (None, ""):
            odds_entries.append(
                {
                    "group_name": market_name,
                    "group_short_name": market_short_name,
                    "name": home_name,
                    "odds": str(home_odds),
                    "value": str(home_line),
                    "tag": "handicap",
                    "status": 1,
                    "match_stage": period_key,
                }
            )
        if away_odds not in (None, ""):
            odds_entries.append(
                {
                    "group_name": market_name,
                    "group_short_name": market_short_name,
                    "name": away_name,
                    "odds": str(away_odds),
                    "value": str(away_line),
                    "tag": "handicap",
                    "status": 1,
                    "match_stage": period_key,
                }
            )
    return odds_entries


def build_start975_total_odds(
    period_key: str,
    total_rows: list[Any],
) -> list[dict[str, Any]]:
    odds_entries = []
    for row in total_rows:
        if not isinstance(row, list) or len(row) < 4:
            continue
        line = row[1]
        over_odds = row[2]
        under_odds = row[3]
        market_name = f"{build_period_name(period_key)}总分"
        market_short_name = f"{build_period_name(period_key)}Total".strip()
        if over_odds not in (None, ""):
            odds_entries.append(
                {
                    "group_name": market_name,
                    "group_short_name": market_short_name,
                    "name": "Over",
                    "odds": str(over_odds),
                    "value": str(line),
                    "tag": "over",
                    "status": 1,
                    "match_stage": period_key,
                }
            )
        if under_odds not in (None, ""):
            odds_entries.append(
                {
                    "group_name": market_name,
                    "group_short_name": market_short_name,
                    "name": "Under",
                    "odds": str(under_odds),
                    "value": str(line),
                    "tag": "under",
                    "status": 1,
                    "match_stage": period_key,
                }
            )
    return odds_entries


def build_start975_winner_odds(
    period_key: str,
    winner_row: list[Any],
    home_name: str,
    away_name: str,
) -> list[dict[str, Any]]:
    if not isinstance(winner_row, list) or len(winner_row) < 2:
        return []

    labels = [home_name, away_name, "Draw"]
    odds_entries = []
    market_name = f"{build_period_name(period_key)}获胜者"
    market_short_name = f"{build_period_name(period_key)}Winner".strip()

    for index, name in enumerate(labels):
        if index >= len(winner_row):
            continue
        odds_value = winner_row[index]
        if odds_value in (None, ""):
            continue
        odds_entries.append(
            {
                "group_name": market_name,
                "group_short_name": market_short_name,
                "name": name,
                "odds": str(odds_value),
                "value": "",
                "tag": "win",
                "status": 1,
                "match_stage": period_key,
            }
        )
    return odds_entries


def build_start975_market_odds(event: list[Any]) -> list[dict[str, Any]]:
    if len(event) <= 8 or not isinstance(event[8], dict):
        return []

    home_name = str(event[1])
    away_name = str(event[2])
    odds_entries: list[dict[str, Any]] = []

    for period_key, period_data in event[8].items():
        if not isinstance(period_data, list) or len(period_data) < 3:
            continue

        odds_entries.extend(
            build_start975_handicap_odds(
                period_key=period_key,
                handicap_rows=period_data[0] or [],
                home_name=home_name,
                away_name=away_name,
            )
        )
        odds_entries.extend(
            build_start975_total_odds(
                period_key=period_key,
                total_rows=period_data[1] or [],
            )
        )
        odds_entries.extend(
            build_start975_winner_odds(
                period_key=period_key,
                winner_row=period_data[2] or [],
                home_name=home_name,
                away_name=away_name,
            )
        )

    return odds_entries


def is_esports_payload(sport: list[Any]) -> bool:
    if not isinstance(sport, list) or len(sport) < 2:
        return False
    name = str(sport[1]).strip().lower()
    return "e sports" in name or "esports" in name or "e-sports" in name


def transform_start975_response(
    payload: dict[str, Any],
    match_kind: int,
) -> dict[str, Any]:
    result = []
    sports = payload.get("n") or []
    default_status = 0

    for sport in sports:
        if not is_esports_payload(sport) or len(sport) < 3:
            continue

        sport_id = sport[0]
        leagues = sport[2] or []
        for league in leagues:
            if not isinstance(league, list) or len(league) < 3:
                continue

            league_id = league[0]
            league_name = str(league[1])
            events = league[2] or []
            game_name = league_name.split(" - ", 1)[0]

            for event in events:
                if not isinstance(event, list) or len(event) < 9:
                    continue

                odds_entries = build_start975_market_odds(event)
                if not odds_entries:
                    continue

                home_name = str(event[1])
                away_name = str(event[2])
                match_id = event[0]
                result.append(
                    {
                        "game_id": sport_id,
                        "tournament_id": league_id,
                        "tournament_logo": "",
                        "status": default_status,
                        "id": match_id,
                        "enable_parlay": 0,
                        "game_name": game_name,
                        "match_name": f"{home_name} - VS - {away_name}",
                        "match_short_name": f"{home_name} - VS - {away_name}",
                        "start_time": format_start975_time(event[4]),
                        "end_time": "",
                        "round": "",
                        "tournament_name": league_name,
                        "tournament_short_name": league_name,
                        "team": [
                            {
                                "id": f"{match_id}_1",
                                "match_id": match_id,
                                "pos": 1,
                                "team_id": f"{match_id}_1",
                                "team_logo": "",
                                "team_name": home_name,
                                "team_short_name": home_name,
                                "score": {},
                            },
                            {
                                "id": f"{match_id}_2",
                                "match_id": match_id,
                                "pos": 2,
                                "team_id": f"{match_id}_2",
                                "team_logo": "",
                                "team_name": away_name,
                                "team_short_name": away_name,
                                "score": {},
                            },
                        ],
                        "odds": odds_entries,
                        "play_count": len(odds_entries),
                        "source": "Start975",
                        "raw_event": event,
                    }
                )

    return {
        "code": 200,
        "result": result,
        "raw_response": payload,
        "meta": {
            "source": "Start975",
            "match_kind": match_kind,
            "result_count": len(result),
        },
    }


def get_start975_matches(
    match_kind: int,
    timeout: int = 20,
    verify: bool = True,
    file_path: Path = START975_TEMPLATE_FILE,
) -> dict[str, Any]:
    responses = []
    for url, headers in build_start975_requests(match_kind=match_kind, file_path=file_path):
        payload = request_json(url=url, headers=headers, timeout=timeout, verify=verify)
        transformed = transform_start975_response(payload=payload, match_kind=match_kind)
        responses.append(transformed)
        if transformed["result"]:
            return transformed

    if responses:
        return responses[-1]

    return {
        "code": 200,
        "result": [],
        "raw_response": {},
        "meta": {
            "source": "Start975",
            "match_kind": match_kind,
            "result_count": 0,
        },
    }


def get_today_matches(
    timeout: int = 20,
    verify: bool = True,
    file_path: Path = START975_TEMPLATE_FILE,
) -> dict[str, Any]:
    return get_start975_matches(
        match_kind=START975_MATCH_KIND_MAP["今日"],
        timeout=timeout,
        verify=verify,
        file_path=file_path,
    )


def get_prematch_matches(
    timeout: int = 20,
    verify: bool = True,
    file_path: Path = START975_TEMPLATE_FILE,
) -> dict[str, Any]:
    return get_start975_matches(
        match_kind=START975_MATCH_KIND_MAP["赛前"],
        timeout=timeout,
        verify=verify,
        file_path=file_path,
    )
