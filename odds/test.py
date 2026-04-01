import json
import re
import sys
from difflib import SequenceMatcher
from typing import Any

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from get_ray_game import get_prematch_matches as get_ray_prematch_matches
from get_ray_game import get_today_matches as get_ray_today_matches
from get_ray_game import enrich_matches_with_odds
from start975_game import get_prematch_matches as get_start975_prematch_matches
from start975_game import get_today_matches as get_start975_today_matches


MATCH_TYPE_OPTIONS = {
    "今日": (get_ray_today_matches, get_start975_today_matches),
    "赛前": (get_ray_prematch_matches, get_start975_prematch_matches),
}
STATUS_TEXT = {
    0: "未开始",
    1: "进行中",
    2: "已结束",
    3: "延期",
    4: "取消",
}


def safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_text(value: str) -> str:
    normalized = (value or "").lower()
    normalized = normalized.replace(" - vs - ", " vs ")
    normalized = normalized.replace(" versus ", " vs ")
    normalized = normalized.replace(" v ", " vs ")
    normalized = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", normalized)
    return " ".join(normalized.split())


def split_match_name(match_name: str) -> list[str]:
    parts = re.split(r"\s+-\s+vs\s+-\s+|\s+vs\s+|\s+v\s+", match_name, flags=re.I)
    return [part.strip() for part in parts if part.strip()]


def extract_team_alias_groups(match: dict[str, Any]) -> list[list[str]]:
    alias_groups = []
    for team in match.get("team") or []:
        aliases = []
        for key in ("team_name", "team_short_name"):
            value = str(team.get(key, "")).strip()
            if value and value not in aliases:
                aliases.append(value)
        if aliases:
            alias_groups.append(aliases)

    if alias_groups:
        return alias_groups

    return [[name] for name in split_match_name(str(match.get("match_name", "")))]


def extract_team_names(match: dict[str, Any]) -> list[str]:
    return [aliases[0] for aliases in extract_team_alias_groups(match) if aliases]


def format_team_names(match: dict[str, Any]) -> str:
    return " VS ".join(extract_team_names(match))


def normalize_line(value: Any) -> str:
    if value in (None, ""):
        return ""
    float_value = safe_float(value)
    if float_value is None:
        return normalize_text(str(value))
    return f"{float_value:.2f}"


def detect_market_period(market_name: str, match_stage: Any) -> int:
    normalized_name = normalize_text(market_name)
    match = re.search(r"(round|period|map)\s*(\d+)", normalized_name)
    if match:
        return int(match.group(2))
    stage_text = str(match_stage)
    if stage_text.isdigit():
        return int(stage_text)
    return 0


def canonicalize_market_name(market_name: str, match_stage: Any) -> str:
    normalized = normalize_text(market_name)
    period = detect_market_period(market_name, match_stage)
    if "winner" in normalized or "获胜者" in market_name:
        base = "winner"
    elif "handicap" in normalized or "让分" in market_name:
        base = "handicap"
    elif "total" in normalized or "总分" in market_name or "总积分" in market_name:
        base = "total"
    else:
        base = normalized or "unknown"
    return f"p{period}_{base}"


def resolve_selection_key(selection: str, alias_groups: list[list[str]]) -> str:
    normalized_selection = normalize_text(selection)
    if not normalized_selection:
        return ""

    for index, aliases in enumerate(alias_groups, start=1):
        normalized_aliases = [normalize_text(alias) for alias in aliases if alias]
        for alias in normalized_aliases:
            if not alias:
                continue
            if normalized_selection == alias:
                return f"team_{index}"
            if normalized_selection in alias or alias in normalized_selection:
                return f"team_{index}"
            if set(normalized_selection.split()) & set(alias.split()):
                return f"team_{index}"

    if normalized_selection in {"over", "大"}:
        return "over"
    if normalized_selection in {"under", "小"}:
        return "under"
    if normalized_selection == "draw":
        return "draw"
    return normalized_selection


def extract_market_rows(match: dict[str, Any], source: str) -> list[dict[str, Any]]:
    alias_groups = extract_team_alias_groups(match)
    market_rows = []
    for odds in match.get("odds") or []:
        market_name = odds.get("group_short_name") or odds.get("group_name") or ""
        match_stage = odds.get("match_stage", "")
        line = odds.get("value") or ""
        selection = odds.get("name") or odds.get("tag") or ""
        price = safe_float(odds.get("odds"))
        market_type = canonicalize_market_name(str(market_name), match_stage)
        selection_key = resolve_selection_key(str(selection), alias_groups)
        line_key = normalize_line(line)
        market_key = f"{market_type}|{line_key}|{selection_key}"
        market_rows.append(
            {
                "source": source,
                "market_name": str(market_name),
                "line": str(line),
                "selection": str(selection),
                "market_type": market_type,
                "selection_key": selection_key,
                "price": price,
                "market_key": market_key,
                "raw": odds,
            }
        )
    return market_rows


def format_odds(match: dict[str, Any]) -> str:
    formatted = []
    for odds in extract_market_rows(match, source="preview")[:4]:
        if odds["selection"] and odds["price"] is not None:
            formatted.append(f"{odds['selection']}: {odds['price']:.2f}")
    return " | ".join(formatted)


def build_standard_match(match: dict[str, Any], source: str) -> dict[str, Any]:
    team_names = extract_team_names(match)
    display_name = " VS ".join(team_names) or str(match.get("match_name", ""))
    return {
        "source": source,
        "id": str(match.get("id", "")),
        "game_name": str(match.get("game_name", "")),
        "tournament_name": str(match.get("tournament_name", "")),
        "match_name": str(match.get("match_name", "")),
        "display_name": display_name,
        "start_time": str(match.get("start_time", "")),
        "status": STATUS_TEXT.get(match.get("status"), str(match.get("status", ""))),
        "team_names": team_names,
        "team_alias_groups": extract_team_alias_groups(match),
        "name_key": normalize_text(display_name or str(match.get("match_name", ""))),
        "teams_key": [normalize_text(name) for name in team_names],
        "odds_summary": format_odds(match),
        "markets": extract_market_rows(match, source=source),
        "raw": match,
    }


def compute_match_score(left_match: dict[str, Any], right_match: dict[str, Any]) -> float:
    left_name = left_match.get("name_key", "")
    right_name = right_match.get("name_key", "")
    name_score = SequenceMatcher(None, left_name, right_name).ratio() if left_name and right_name else 0.0
    left_teams = " ".join(left_match.get("teams_key", []))
    right_teams = " ".join(right_match.get("teams_key", []))
    team_score = SequenceMatcher(None, left_teams, right_teams).ratio() if left_teams and right_teams else 0.0
    tournament_score = SequenceMatcher(
        None,
        normalize_text(left_match.get("tournament_name", "")),
        normalize_text(right_match.get("tournament_name", "")),
    ).ratio()
    game_score = (
        1.0
        if normalize_text(left_match.get("game_name", "")) == normalize_text(right_match.get("game_name", ""))
        and left_match.get("game_name")
        else 0.0
    )
    time_score = (
        1.0
        if left_match.get("start_time") and left_match.get("start_time") == right_match.get("start_time")
        else 0.0
    )
    return min(
        1.0,
        max(name_score, team_score) * 0.45
        + min(name_score, team_score) * 0.2
        + tournament_score * 0.15
        + game_score * 0.1
        + time_score * 0.1,
    )


def compare_markets(ray_match: dict[str, Any], start_match: dict[str, Any], min_delta: float) -> list[dict[str, Any]]:
    start_market_map = {
        market["market_key"]: market for market in start_match.get("markets", [])
    }
    comparisons = []
    for ray_market in ray_match.get("markets", []):
        start_market = start_market_map.get(ray_market["market_key"])
        if start_market is None:
            continue
        ray_price = ray_market.get("price")
        start_price = start_market.get("price")
        if ray_price is None or start_price is None:
            continue

        delta = start_price - ray_price
        comparisons.append(
            {
                "market_name": ray_market.get("market_name", ""),
                "line": ray_market.get("line", ""),
                "selection": ray_market.get("selection", ""),
                "ray_price": ray_price,
                "start_price": start_price,
                "delta": delta,
                "highlight": abs(delta) >= min_delta,
                "ray_raw": ray_market.get("raw", {}),
                "start_raw": start_market.get("raw", {}),
            }
        )
    comparisons.sort(key=lambda item: abs(item["delta"]), reverse=True)
    return comparisons


def build_match_pairs(
    ray_matches: list[dict[str, Any]],
    start_matches: list[dict[str, Any]],
    min_delta: float,
    manual_overrides: dict[str, str] | None = None,
    match_threshold: float = 0.72,
) -> list[dict[str, Any]]:
    manual_overrides = manual_overrides or {}
    start_match_map = {match["id"]: match for match in start_matches}
    used_start_ids: set[str] = set()
    pairs = []

    for ray_match in ray_matches:
        ray_id = ray_match["id"]
        if ray_id in manual_overrides and manual_overrides[ray_id] in start_match_map:
            start_match = start_match_map[manual_overrides[ray_id]]
            used_start_ids.add(start_match["id"])
            comparisons = compare_markets(ray_match, start_match, min_delta=min_delta)
            pairs.append(
                {
                    "status": "人工匹配",
                    "ray_match": ray_match,
                    "start_match": start_match,
                    "score": 1.0,
                    "markets": comparisons,
                    "manual": True,
                }
            )
            continue

        best_match = None
        best_score = 0.0
        for start_match in start_matches:
            if start_match["id"] in used_start_ids:
                continue
            score = compute_match_score(ray_match, start_match)
            if score > best_score:
                best_score = score
                best_match = start_match

        if best_match is None or best_score < match_threshold * 0.5:
            pairs.append(
                {
                    "status": "仅 Ray",
                    "ray_match": ray_match,
                    "start_match": None,
                    "score": best_score,
                    "markets": [],
                    "manual": False,
                }
            )
            continue

        comparisons = compare_markets(ray_match, best_match, min_delta=min_delta)
        if best_score >= match_threshold:
            status = "已匹配"
            used_start_ids.add(best_match["id"])
        else:
            status = "待确认"

        pairs.append(
            {
                "status": status,
                "ray_match": ray_match,
                "start_match": best_match,
                "score": best_score,
                "markets": comparisons,
                "manual": False,
            }
        )

    matched_start_ids = {
        pair["start_match"]["id"]
        for pair in pairs
        if pair.get("start_match") and pair["status"] in {"已匹配", "人工匹配"}
    }
    for start_match in start_matches:
        if start_match["id"] in matched_start_ids:
            continue
        if any(
            pair.get("start_match", {}).get("id") == start_match["id"]
            for pair in pairs
            if pair["status"] == "待确认"
        ):
            continue
        pairs.append(
            {
                "status": "仅 Start975",
                "ray_match": None,
                "start_match": start_match,
                "score": 0.0,
                "markets": [],
                "manual": False,
            }
        )

    return pairs


def build_source_row(name: str, response: dict[str, Any], error: str = "") -> dict[str, Any]:
    result = response.get("result") or []
    meta = response.get("meta") or {}
    notes = []
    if meta.get("total_pages"):
        notes.append(f"页数: {meta['total_pages']}")
    if meta.get("include_odds") is not None:
        notes.append("已拉取完整盘口" if meta["include_odds"] else "仅比赛列表")
    if meta.get("note"):
        notes.append(meta["note"])
    if error:
        notes.append(error)
    return {
        "source": name,
        "status": "失败" if error else "已完成",
        "count": len(result) if isinstance(result, list) else 0,
        "note": "；".join(notes),
    }


def build_workbench_payload(
    ray_response: dict[str, Any] | None,
    start_response: dict[str, Any] | None,
    ray_error: str,
    start_error: str,
    min_delta: float,
    manual_overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    ray_result = (ray_response or {}).get("result") or []
    start_result = (start_response or {}).get("result") or []
    ray_matches = [build_standard_match(match, source="Ray") for match in ray_result]
    start_matches = [build_standard_match(match, source="Start975") for match in start_result]
    pairs = build_match_pairs(
        ray_matches=ray_matches,
        start_matches=start_matches,
        min_delta=min_delta,
        manual_overrides=manual_overrides,
    )
    highlighted_market_count = sum(
        1 for pair in pairs for market in pair["markets"] if abs(market["delta"]) >= min_delta
    )
    matched_count = sum(1 for pair in pairs if pair["status"] in {"已匹配", "人工匹配"})
    pending_count = sum(1 for pair in pairs if pair["status"] == "待确认")
    manual_count = sum(1 for pair in pairs if pair["status"] == "人工匹配")
    return {
        "ray_response": ray_response or {},
        "start_response": start_response or {},
        "ray_error": ray_error,
        "start_error": start_error,
        "pairs": pairs,
        "ray_matches": ray_matches,
        "start_matches": start_matches,
        "stats": {
            "ray_count": len(ray_matches),
            "start_count": len(start_matches),
            "matched_count": matched_count,
            "pending_count": pending_count,
            "manual_count": manual_count,
            "highlighted_market_count": highlighted_market_count,
        },
        "source_rows": [
            build_source_row("Ray", ray_response or {}, ray_error),
            build_source_row("Start975", start_response or {}, start_error),
        ],
    }


class FetchThread(QThread):
    success = Signal(dict)
    failure = Signal(str)

    def __init__(self, match_type_name: str, verify: bool, min_delta: float) -> None:
        super().__init__()
        self.match_type_name = match_type_name
        self.verify = verify
        self.min_delta = min_delta

    def run(self) -> None:
        ray_response = None
        start_response = None
        ray_error = ""
        start_error = ""

        ray_fetcher, start_fetcher = MATCH_TYPE_OPTIONS[self.match_type_name]
        try:
            ray_response = ray_fetcher(verify=self.verify, include_odds=False)
        except Exception as exc:
            ray_error = str(exc)

        try:
            start_response = start_fetcher(verify=self.verify)
        except Exception as exc:
            start_error = str(exc)

        if ray_error and start_error:
            self.failure.emit(f"Ray 与 Start975 均获取失败：{ray_error} | {start_error}")
            return

        ray_matches_raw = (ray_response or {}).get("result") or []
        start_matches_raw = (start_response or {}).get("result") or []
        ray_standard = [build_standard_match(match, source="Ray") for match in ray_matches_raw]
        start_standard = [build_standard_match(match, source="Start975") for match in start_matches_raw]

        candidate_ids: set[str] = set()
        for ray_match in ray_standard:
            best_score = 0.0
            for start_match in start_standard:
                score = compute_match_score(ray_match, start_match)
                if score > best_score:
                    best_score = score
            if best_score >= 0.55:
                candidate_ids.add(ray_match["id"])

        candidate_matches = [match for match in ray_matches_raw if str(match.get("id", "")) in candidate_ids]
        enriched_matches = enrich_matches_with_odds(
            matches=candidate_matches,
            timeout=20,
            verify=self.verify,
            max_workers=12,
        )
        enriched_by_id = {str(match.get("id", "")): match for match in enriched_matches}
        merged_ray_matches = [
            enriched_by_id.get(str(match.get("id", "")), match) for match in ray_matches_raw
        ]
        merged_ray_response = dict(ray_response or {})
        merged_ray_response["result"] = merged_ray_matches
        merged_ray_response.setdefault("meta", {})
        merged_ray_response["meta"]["include_odds"] = False
        merged_ray_response["meta"]["enriched_count"] = len(enriched_matches)

        self.success.emit(
            build_workbench_payload(
                ray_response=merged_ray_response,
                start_response=start_response,
                ray_error=ray_error,
                start_error=start_error,
                min_delta=self.min_delta,
            )
        )


class RayGameWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.fetch_thread = None
        self.current_payload: dict[str, Any] = {}
        self.filtered_pairs: list[dict[str, Any]] = []
        self.manual_overrides: dict[str, str] = {}
        self.setWindowTitle("电竞比赛与盘口比对工作台")
        self.resize(1650, 980)
        self._build_ui()

    def _build_ui(self) -> None:
        central_widget = QWidget()
        root_layout = QVBoxLayout(central_widget)

        toolbar_layout = QHBoxLayout()
        title_label = QLabel("电竞比赛与盘口比对工作台")
        title_label.setStyleSheet("font-size: 24px; font-weight: 600;")
        toolbar_layout.addWidget(title_label)
        toolbar_layout.addSpacing(18)

        toolbar_layout.addWidget(QLabel("数据源"))
        self.source_combo = QComboBox()
        self.source_combo.addItems(["Ray + Start975"])
        toolbar_layout.addWidget(self.source_combo)

        toolbar_layout.addWidget(QLabel("数据类型"))
        self.match_type_combo = QComboBox()
        self.match_type_combo.addItems(MATCH_TYPE_OPTIONS.keys())
        toolbar_layout.addWidget(self.match_type_combo)

        toolbar_layout.addWidget(QLabel("差值阈值"))
        self.delta_spin = QDoubleSpinBox()
        self.delta_spin.setDecimals(2)
        self.delta_spin.setSingleStep(0.01)
        self.delta_spin.setRange(0.00, 10.00)
        self.delta_spin.setValue(0.05)
        self.delta_spin.valueChanged.connect(self.rebuild_payload)
        toolbar_layout.addWidget(self.delta_spin)

        self.verify_checkbox = QCheckBox("校验证书")
        self.verify_checkbox.setChecked(True)
        toolbar_layout.addWidget(self.verify_checkbox)

        self.only_matched_checkbox = QCheckBox("仅显示已确认匹配")
        self.only_matched_checkbox.stateChanged.connect(self.apply_pair_filters)
        toolbar_layout.addWidget(self.only_matched_checkbox)

        self.only_diff_checkbox = QCheckBox("仅显示有差价盘口")
        self.only_diff_checkbox.stateChanged.connect(self.apply_pair_filters)
        toolbar_layout.addWidget(self.only_diff_checkbox)

        self.fetch_button = QPushButton("同步比赛与盘口")
        self.fetch_button.clicked.connect(self.fetch_data)
        toolbar_layout.addWidget(self.fetch_button)
        toolbar_layout.addStretch()
        root_layout.addLayout(toolbar_layout)

        self.summary_label = QLabel("请选择今日或赛前后点击“同步比赛与盘口”。")
        self.summary_label.setStyleSheet("padding: 4px 0; color: #444;")
        root_layout.addWidget(self.summary_label)

        self.tabs = QTabWidget()
        root_layout.addWidget(self.tabs)
        self._build_overview_tab()
        self._build_match_tab()
        self._build_market_tab()
        self._build_raw_tab()

        self.setCentralWidget(central_widget)

    def _build_overview_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        stats_layout = QHBoxLayout()
        self.ray_stat_label = QLabel("Ray: 0 场")
        self.start_stat_label = QLabel("Start975: 0 场")
        self.match_stat_label = QLabel("已匹配: 0 场")
        self.market_stat_label = QLabel("高亮盘口: 0 个")
        for label in [
            self.ray_stat_label,
            self.start_stat_label,
            self.match_stat_label,
            self.market_stat_label,
        ]:
            label.setStyleSheet("font-size: 15px; padding: 8px 12px; background: #f4f6f8;")
            stats_layout.addWidget(label)
        stats_layout.addStretch()
        layout.addLayout(stats_layout)

        self.source_table = QTableWidget(0, 4)
        self.source_table.setHorizontalHeaderLabels(["数据源", "状态", "比赛数", "说明"])
        self.source_table.verticalHeader().setVisible(False)
        self.source_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.source_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.source_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.source_table)

        self.overview_text = QPlainTextEdit()
        self.overview_text.setReadOnly(True)
        layout.addWidget(self.overview_text)

        self.tabs.addTab(tab, "比赛总览")

    def _build_match_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.pair_table = QTableWidget(0, 9)
        self.pair_table.setHorizontalHeaderLabels(
            [
                "状态",
                "项目",
                "标准比赛",
                "开始时间",
                "Ray 比赛",
                "Start975 比赛",
                "匹配分数",
                "盘口数",
                "高亮数",
            ]
        )
        self.pair_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.pair_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.pair_table.setAlternatingRowColors(True)
        self.pair_table.verticalHeader().setVisible(False)
        self.pair_table.itemSelectionChanged.connect(self.on_pair_selection_changed)
        pair_header = self.pair_table.horizontalHeader()
        pair_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        pair_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        pair_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.pair_table)

        manual_layout = QHBoxLayout()
        manual_layout.addWidget(QLabel("人工匹配 Start975"))
        self.manual_match_combo = QComboBox()
        manual_layout.addWidget(self.manual_match_combo)
        self.apply_override_button = QPushButton("应用人工匹配")
        self.apply_override_button.clicked.connect(self.apply_manual_override)
        manual_layout.addWidget(self.apply_override_button)
        self.clear_override_button = QPushButton("清除人工匹配")
        self.clear_override_button.clicked.connect(self.clear_manual_override)
        manual_layout.addWidget(self.clear_override_button)
        manual_layout.addStretch()
        layout.addLayout(manual_layout)

        splitter = QSplitter()
        self.pair_detail_text = QPlainTextEdit()
        self.pair_detail_text.setReadOnly(True)
        splitter.addWidget(self.pair_detail_text)
        self.matching_note_text = QPlainTextEdit()
        self.matching_note_text.setReadOnly(True)
        splitter.addWidget(self.matching_note_text)
        splitter.setSizes([780, 720])
        layout.addWidget(splitter)

        self.tabs.addTab(tab, "比赛匹配")

    def _build_market_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.market_title_label = QLabel("请先在“比赛匹配”页签中选中一组比赛。")
        self.market_title_label.setStyleSheet("padding: 4px 0; color: #444;")
        layout.addWidget(self.market_title_label)

        self.market_table = QTableWidget(0, 7)
        self.market_table.setHorizontalHeaderLabels(
            ["盘口类型", "盘口参数", "选项", "Ray", "Start975", "差值", "状态"]
        )
        self.market_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.market_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.market_table.verticalHeader().setVisible(False)
        market_header = self.market_table.horizontalHeader()
        market_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        market_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.market_table)

        self.market_detail_text = QPlainTextEdit()
        self.market_detail_text.setReadOnly(True)
        layout.addWidget(self.market_detail_text)

        self.tabs.addTab(tab, "盘口匹配")

    def _build_raw_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        splitter = QSplitter()

        self.ray_raw_text = QPlainTextEdit()
        self.ray_raw_text.setReadOnly(True)
        splitter.addWidget(self.ray_raw_text)

        self.start_raw_text = QPlainTextEdit()
        self.start_raw_text.setReadOnly(True)
        splitter.addWidget(self.start_raw_text)

        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        splitter.addWidget(self.log_text)

        splitter.setSizes([560, 560, 320])
        layout.addWidget(splitter)
        self.tabs.addTab(tab, "原始数据/日志")

    def fetch_data(self) -> None:
        match_type_name = self.match_type_combo.currentText()
        verify = self.verify_checkbox.isChecked()
        min_delta = self.delta_spin.value()

        self.fetch_button.setEnabled(False)
        self.summary_label.setText(f"正在同步 {match_type_name} 的完整比赛列表与盘口...")
        self.manual_overrides = {}
        self.fetch_thread = FetchThread(
            match_type_name=match_type_name,
            verify=verify,
            min_delta=min_delta,
        )
        self.fetch_thread.success.connect(self.on_fetch_success)
        self.fetch_thread.failure.connect(self.on_fetch_failure)
        self.fetch_thread.finished.connect(self.on_fetch_finished)
        self.fetch_thread.start()

    def on_fetch_success(self, payload: dict[str, Any]) -> None:
        self.current_payload = payload
        self.refresh_view()

    def on_fetch_failure(self, message: str) -> None:
        self.summary_label.setText(message)
        QMessageBox.critical(self, "同步失败", message)

    def on_fetch_finished(self) -> None:
        self.fetch_button.setEnabled(True)

    def rebuild_payload(self) -> None:
        if not self.current_payload:
            return
        self.current_payload = build_workbench_payload(
            ray_response=self.current_payload.get("ray_response"),
            start_response=self.current_payload.get("start_response"),
            ray_error=self.current_payload.get("ray_error", ""),
            start_error=self.current_payload.get("start_error", ""),
            min_delta=self.delta_spin.value(),
            manual_overrides=self.manual_overrides,
        )
        self.refresh_view()

    def refresh_view(self) -> None:
        self.update_overview_tab()
        self.update_raw_tab()
        self.apply_pair_filters()
        stats = self.current_payload.get("stats", {})
        match_type_name = self.match_type_combo.currentText()
        self.summary_label.setText(
            f"{match_type_name}同步完成：Ray {stats.get('ray_count', 0)} 场，"
            f"Start975 {stats.get('start_count', 0)} 场，"
            f"自动/人工已匹配 {stats.get('matched_count', 0)} 场，"
            f"待确认 {stats.get('pending_count', 0)} 场，"
            f"人工覆盖 {stats.get('manual_count', 0)} 场。"
        )

    def update_overview_tab(self) -> None:
        stats = self.current_payload.get("stats", {})
        self.ray_stat_label.setText(f"Ray: {stats.get('ray_count', 0)} 场")
        self.start_stat_label.setText(f"Start975: {stats.get('start_count', 0)} 场")
        self.match_stat_label.setText(
            f"已匹配: {stats.get('matched_count', 0)} 场 / 待确认: {stats.get('pending_count', 0)} 场"
        )
        self.market_stat_label.setText(
            f"高亮盘口: {stats.get('highlighted_market_count', 0)} 个"
        )

        source_rows = self.current_payload.get("source_rows", [])
        self.source_table.setRowCount(len(source_rows))
        for row_index, row in enumerate(source_rows):
            values = [
                row.get("source", ""),
                row.get("status", ""),
                str(row.get("count", 0)),
                row.get("note", ""),
            ]
            for column_index, value in enumerate(values):
                self.source_table.setItem(row_index, column_index, QTableWidgetItem(value))

        overview_lines = [
            f"Ray 完整比赛数：{stats.get('ray_count', 0)}",
            f"Start975 完整比赛数：{stats.get('start_count', 0)}",
            f"已匹配场次：{stats.get('matched_count', 0)}",
            f"待人工确认场次：{stats.get('pending_count', 0)}",
            f"人工匹配场次：{stats.get('manual_count', 0)}",
            f"高亮盘口数：{stats.get('highlighted_market_count', 0)}",
        ]
        self.overview_text.setPlainText("\n".join(overview_lines))

    def update_raw_tab(self) -> None:
        ray_response = self.current_payload.get("ray_response", {})
        start_response = self.current_payload.get("start_response", {})
        self.ray_raw_text.setPlainText(json.dumps(ray_response, ensure_ascii=False, indent=2))
        self.start_raw_text.setPlainText(
            json.dumps(start_response.get("raw_response", start_response), ensure_ascii=False, indent=2)
        )

        logs = []
        if self.current_payload.get("ray_error"):
            logs.append(f"Ray 错误：{self.current_payload['ray_error']}")
        else:
            logs.append("Ray 已获取完整比赛列表和盘口")
        if self.current_payload.get("start_error"):
            logs.append(f"Start975 错误：{self.current_payload['start_error']}")
        else:
            logs.append("Start975 已获取完整比赛列表和盘口")
        logs.append(f"人工匹配覆盖：{len(self.manual_overrides)}")
        self.log_text.setPlainText("\n".join(logs))

    def apply_pair_filters(self) -> None:
        pairs = self.current_payload.get("pairs", [])
        if not pairs:
            self.filtered_pairs = []
            self.pair_table.setRowCount(0)
            self.market_table.setRowCount(0)
            self.market_title_label.setText("请先完成同步。")
            self.pair_detail_text.clear()
            self.matching_note_text.clear()
            self.market_detail_text.clear()
            self.manual_match_combo.clear()
            return

        min_delta = self.delta_spin.value()
        filtered_pairs = []
        for pair in pairs:
            highlight_count = sum(
                1 for market in pair["markets"] if abs(market["delta"]) >= min_delta
            )
            if self.only_matched_checkbox.isChecked() and pair["status"] not in {"已匹配", "人工匹配"}:
                continue
            if self.only_diff_checkbox.isChecked() and highlight_count == 0:
                continue
            pair["highlight_count"] = highlight_count
            filtered_pairs.append(pair)

        self.filtered_pairs = filtered_pairs
        self.populate_pair_table()

    def populate_pair_table(self) -> None:
        self.pair_table.setRowCount(len(self.filtered_pairs))
        for row_index, pair in enumerate(self.filtered_pairs):
            ray_match = pair.get("ray_match")
            start_match = pair.get("start_match")
            base_match = ray_match or start_match or {}
            values = [
                pair.get("status", ""),
                base_match.get("game_name", ""),
                base_match.get("display_name", ""),
                base_match.get("start_time", ""),
                ray_match.get("match_name", "") if ray_match else "",
                start_match.get("match_name", "") if start_match else "",
                f"{pair.get('score', 0.0):.2f}",
                str(len(pair.get("markets", []))),
                str(pair.get("highlight_count", 0)),
            ]
            for column_index, value in enumerate(values):
                self.pair_table.setItem(row_index, column_index, QTableWidgetItem(value))

        if self.filtered_pairs:
            self.pair_table.selectRow(0)
        else:
            self.pair_detail_text.setPlainText("当前过滤条件下没有可显示的比赛。")
            self.matching_note_text.clear()
            self.market_table.setRowCount(0)
            self.market_title_label.setText("当前没有可比较的盘口。")
            self.market_detail_text.clear()
            self.manual_match_combo.clear()

    def current_selected_pair(self) -> dict[str, Any] | None:
        current_row = self.pair_table.currentRow()
        if current_row < 0 or current_row >= len(self.filtered_pairs):
            return None
        return self.filtered_pairs[current_row]

    def on_pair_selection_changed(self) -> None:
        pair = self.current_selected_pair()
        if pair is None:
            return
        self.update_pair_detail(pair)
        self.update_market_table(pair)
        self.populate_manual_match_combo(pair)

    def populate_manual_match_combo(self, pair: dict[str, Any]) -> None:
        self.manual_match_combo.clear()
        ray_match = pair.get("ray_match")
        start_matches = self.current_payload.get("start_matches", [])
        if not ray_match:
            self.manual_match_combo.setEnabled(False)
            self.apply_override_button.setEnabled(False)
            self.clear_override_button.setEnabled(False)
            return

        self.manual_match_combo.setEnabled(True)
        self.apply_override_button.setEnabled(True)
        self.clear_override_button.setEnabled(True)
        self.manual_match_combo.addItem("请选择 Start975 比赛", "")
        for start_match in start_matches:
            label = f"{start_match['display_name']} | {start_match['tournament_name']} | {start_match['start_time']}"
            self.manual_match_combo.addItem(label, start_match["id"])

        current_override = self.manual_overrides.get(ray_match["id"])
        current_start_id = current_override or (pair.get("start_match") or {}).get("id", "")
        index = self.manual_match_combo.findData(current_start_id)
        if index >= 0:
            self.manual_match_combo.setCurrentIndex(index)

    def apply_manual_override(self) -> None:
        pair = self.current_selected_pair()
        if pair is None or not pair.get("ray_match"):
            return

        start_id = self.manual_match_combo.currentData()
        if not start_id:
            QMessageBox.information(self, "提示", "请先选择一个 Start975 比赛。")
            return

        self.manual_overrides[pair["ray_match"]["id"]] = str(start_id)
        self.rebuild_payload()

    def clear_manual_override(self) -> None:
        pair = self.current_selected_pair()
        if pair is None or not pair.get("ray_match"):
            return
        self.manual_overrides.pop(pair["ray_match"]["id"], None)
        self.rebuild_payload()

    def update_pair_detail(self, pair: dict[str, Any]) -> None:
        pair_summary = {
            "status": pair.get("status", ""),
            "score": round(pair.get("score", 0.0), 4),
            "ray_match": pair.get("ray_match", {}),
            "start_match": pair.get("start_match", {}),
        }
        self.pair_detail_text.setPlainText(json.dumps(pair_summary, ensure_ascii=False, indent=2))

        notes = [
            f"匹配状态：{pair.get('status', '')}",
            f"匹配分数：{pair.get('score', 0.0):.2f}",
            f"可比较盘口数：{len(pair.get('markets', []))}",
            f"高亮盘口数：{pair.get('highlight_count', 0)}",
        ]
        if pair.get("status") == "人工匹配":
            notes.append("该场比赛已通过人工方式绑定。")
        elif pair.get("status") == "待确认":
            notes.append("自动匹配结果相近，但建议人工确认。")
        elif pair.get("status") == "仅 Ray":
            notes.append("当前只有 Ray 侧比赛，暂未找到对应 Start975 场次。")
        elif pair.get("status") == "仅 Start975":
            notes.append("当前只有 Start975 侧比赛，暂未找到对应 Ray 场次。")
        else:
            notes.append("当前为自动高置信匹配结果。")
        self.matching_note_text.setPlainText("\n".join(notes))

    def update_market_table(self, pair: dict[str, Any]) -> None:
        markets = pair.get("markets", [])
        min_delta = self.delta_spin.value()
        current_match = pair.get("ray_match") or pair.get("start_match") or {}
        self.market_title_label.setText(f"当前比赛：{current_match.get('display_name', '')}")
        self.market_table.setRowCount(len(markets))

        for row_index, market in enumerate(markets):
            delta = market.get("delta", 0.0)
            values = [
                market.get("market_name", ""),
                market.get("line", ""),
                market.get("selection", ""),
                f"{market.get('ray_price', 0.0):.2f}",
                f"{market.get('start_price', 0.0):.2f}",
                f"{delta:+.2f}",
                "高亮" if abs(delta) >= min_delta else "观察",
            ]
            for column_index, value in enumerate(values):
                self.market_table.setItem(row_index, column_index, QTableWidgetItem(value))

        if markets:
            self.market_detail_text.setPlainText(json.dumps(markets, ensure_ascii=False, indent=2))
        else:
            self.market_detail_text.setPlainText(
                "当前比赛没有找到可直接对齐的同盘口。\n\n"
                "可以先在“比赛匹配”里做人工绑定，后续再继续扩展盘口映射规则。"
            )


def main() -> None:
    app = QApplication(sys.argv)
    window = RayGameWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
