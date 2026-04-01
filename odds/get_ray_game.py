import json
import ssl
from concurrent.futures import ThreadPoolExecutor, as_completed
import subprocess
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import certifi


RAY_MATCH_LIST_URL = "https://incpgameinfo.esportsworldlink.com/v2/match"
RAY_MATCH_ODDS_URL = "https://incpgameinfo.esportsworldlink.com/v2/odds"
RAY_PAGE_SIZE = 30
RAY_MATCH_TYPE_MAP = {
    "今日": 2,
    "赛前": 3,
}
RAY_ESPORTS_KEYWORDS = (
    "英雄联盟",
    "反恐精英",
    "cs2",
    "dota",
    "刀塔",
    "王者荣耀",
    "无畏契约",
    "valorant",
    "守望先锋",
    "pubg",
    "绝地求生",
    "apex",
    "星际争霸",
    "炉石",
    "彩虹六号",
)
RAY_HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
    "cache-control": "no-cache",
    "lang": "zh-CN",
    "origin": "https://www.ray003.com",
    "pragma": "no-cache",
    "priority": "u=1, i",
    "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Microsoft Edge";v="146"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"macOS"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "cross-site",
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/146.0.0.0 Safari/537.36 Edg/146.0.0.0"
    ),
}
DEFAULT_HEADERS = RAY_HEADERS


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
            request = Request(url, headers=headers, method="GET")
            context = create_ssl_context(verify=verify)
            with urlopen(request, timeout=timeout, context=context) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            last_error = exc
    return request_json_via_curl(
        url=url,
        headers=headers,
        timeout=timeout,
        verify=verify,
        cause=last_error,
    )


def request_json_via_curl(
    url: str,
    headers: dict[str, str],
    timeout: int,
    verify: bool,
    cause: Exception | None = None,
) -> dict[str, Any]:
    command = ["curl", "-sS", "--max-time", str(timeout)]
    if not verify:
        command.append("-k")
    command.append(url)
    for header_name, header_value in headers.items():
        command.extend(["-H", f"{header_name}: {header_value}"])

    try:
        output = subprocess.check_output(command)
    except Exception as exc:
        error_message = f"curl 请求失败: {exc}"
        if cause is not None:
            error_message = f"{cause} | {error_message}"
        raise RuntimeError(error_message) from exc

    try:
        return json.loads(output.decode("utf-8", errors="ignore"))
    except Exception as exc:
        raise RuntimeError("curl 返回内容不是 JSON") from exc


def is_esports_match(match: dict[str, Any]) -> bool:
    game_name = str(match.get("game_name", "")).strip()
    if not game_name:
        return False
    tournament_name = str(match.get("tournament_name", "")).strip()
    combined = f"{game_name} {tournament_name}".lower()
    return any(keyword.lower() in combined for keyword in RAY_ESPORTS_KEYWORDS)


def get_match_page(
    match_type: int,
    page: int = 1,
    timeout: int = 20,
    verify: bool = True,
) -> dict[str, Any]:
    params = urlencode({"match_type": match_type, "page": page})
    return request_json(
        url=f"{RAY_MATCH_LIST_URL}?{params}",
        headers=RAY_HEADERS,
        timeout=timeout,
        verify=verify,
    )


def get_match_odds(
    match_id: int | str,
    timeout: int = 20,
    verify: bool = True,
) -> dict[str, Any]:
    params = urlencode({"match_id": match_id})
    return request_json(
        url=f"{RAY_MATCH_ODDS_URL}?{params}",
        headers=RAY_HEADERS,
        timeout=timeout,
        verify=verify,
    )


def get_all_match_pages(
    match_type: int,
    timeout: int = 20,
    verify: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    all_matches: list[dict[str, Any]] = []
    page = 1
    while True:
        payload = get_match_page(
            match_type=match_type,
            page=page,
            timeout=timeout,
            verify=verify,
        )
        page_matches = payload.get("result") or []
        esports_matches = [match for match in page_matches if is_esports_match(match)]
        all_matches.extend(esports_matches)
        if len(page_matches) < RAY_PAGE_SIZE:
            return all_matches, page
        page += 1


def enrich_match_with_odds(
    match: dict[str, Any],
    timeout: int = 20,
    verify: bool = True,
) -> dict[str, Any]:
    odds_payload = get_match_odds(
        match_id=match["id"],
        timeout=timeout,
        verify=verify,
    )
    detailed_match = odds_payload.get("result") or {}
    if not detailed_match:
        return dict(match)
    merged_match = dict(match)
    merged_match.update(detailed_match)
    return merged_match


def enrich_matches_with_odds(
    matches: list[dict[str, Any]],
    timeout: int = 20,
    verify: bool = True,
    max_workers: int = 10,
) -> list[dict[str, Any]]:
    if not matches:
        return []

    results_by_id: dict[Any, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(enrich_match_with_odds, match, timeout, verify): match
            for match in matches
        }
        for future in as_completed(futures):
            match = futures[future]
            match_id = match.get("id")
            try:
                results_by_id[match_id] = future.result()
            except Exception:
                results_by_id[match_id] = dict(match)

    return [results_by_id.get(match.get("id"), dict(match)) for match in matches]


def get_all_matches(
    match_type: int,
    timeout: int = 20,
    verify: bool = True,
    include_odds: bool = True,
    max_workers: int = 10,
) -> dict[str, Any]:
    matches, total_pages = get_all_match_pages(
        match_type=match_type,
        timeout=timeout,
        verify=verify,
    )
    if include_odds:
        matches = enrich_matches_with_odds(
            matches=matches,
            timeout=timeout,
            verify=verify,
            max_workers=max_workers,
        )
    return {
        "code": 200,
        "result": matches,
        "meta": {
            "source": "Ray",
            "match_type": match_type,
            "total_pages": total_pages,
            "result_count": len(matches),
            "include_odds": include_odds,
            "max_workers": max_workers if include_odds else 0,
        },
    }


def get_today_matches(
    timeout: int = 20,
    verify: bool = True,
    include_odds: bool = True,
    max_workers: int = 10,
) -> dict[str, Any]:
    return get_all_matches(
        match_type=RAY_MATCH_TYPE_MAP["今日"],
        timeout=timeout,
        verify=verify,
        include_odds=include_odds,
        max_workers=max_workers,
    )


def get_prematch_matches(
    timeout: int = 20,
    verify: bool = True,
    include_odds: bool = True,
    max_workers: int = 10,
) -> dict[str, Any]:
    return get_all_matches(
        match_type=RAY_MATCH_TYPE_MAP["赛前"],
        timeout=timeout,
        verify=verify,
        include_odds=include_odds,
        max_workers=max_workers,
    )
