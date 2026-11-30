import html
import math
import re
from datetime import datetime, time, timedelta, timezone
from time import monotonic
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import streamlit as st

from api_client import (
    APIError,
    get_analysis,
    get_analysis_list,
    health_check,
    run_collection_pipeline,
    start_analysis,
    submit_final_decision,
    submit_human_review,
)

st.set_page_config(
    page_title="LG CNS 입찰 검토 시스템",
    page_icon="📋",
    layout="wide",
    initial_sidebar_state="expanded",
)

# pj의 넓이·카드·상단 바를 현재 화면에 필요한 범위로 적용한다.
st.markdown("""
<style>
:root {--ui-bg:#F5F7FB;--ui-sidebar:#F0F3F9;--ui-surface:#FFFFFF;--ui-ink:#253047;
       --ui-muted:#8490A5;--ui-line:#E0E6F0;--ui-accent:#3568E8}
.stApp,[data-testid="stAppViewContainer"],[data-testid="stMain"] {
    background:var(--ui-bg);color:var(--ui-ink)}
[data-testid="stHeader"] {background:transparent!important}
[data-testid="stElementContainer"]:has(> [data-testid="stMarkdownContainer"] style) {
    display:none!important}
.block-container {max-width:1320px;padding-top:0!important;padding-right:1.5rem;
                  padding-bottom:4rem;padding-left:1.5rem}
.st-key-top_header {position:sticky!important;top:0!important;z-index:999!important;
                    background:var(--ui-surface)!important;border-bottom:1px solid var(--ui-line);
                    box-shadow:0 2px 8px rgba(27,28,32,.05);
                    padding: 0 28px !important; }
.app-brand {height:64px;display:flex;align-items:center;gap:20px;white-space:nowrap}
.app-title,.app-subtitle {font-size:21px;line-height:1.25;color:var(--ui-ink);
                         letter-spacing:-.01em}
.app-title {font-weight:700}
.app-subtitle {font-weight:400}
.backend-badge-wrap {height:64px;display:flex;align-items:center;justify-content:flex-end;
                     padding-right:8px;box-sizing:border-box}
[data-testid="stHorizontalBlock"]:has(.app-brand) {
    min-height:64px;align-items:center!important;margin:0!important}
[data-testid="stAppViewContainer"]:has([data-testid="stSidebarCollapsedControl"])
    .st-key-app_header {padding-left:44px!important}
[data-testid="stHorizontalBlock"]:has(.app-brand) [data-testid="stMarkdownContainer"] {
    margin-bottom:0!important}
.backend-badge {display:inline-block;padding:6px 10px;border-radius:999px;
                border:1px solid var(--ui-line);background:var(--ui-surface);
                color:var(--ui-muted);font-size:12px;white-space:nowrap}
.backend-badge.ok {color:#0f7a4b;background:#e3f4ea;border-color:#cdebd7}
[data-testid="stMetric"],[data-testid="stVerticalBlockBorderWrapper"] {
    background:var(--ui-surface)!important;border:1px solid var(--ui-line);border-radius:10px}
[data-testid="stMetric"] {padding:14px 16px}
[data-testid="stMetricValue"] {font-size:22px}
.st-key-analysis_collection_button button,
.st-key-analysis_collection_start button {
    background:#3861F5!important;border-color:#3861F5!important;color:#fff!important;
    display:flex!important;align-items:center!important;justify-content:center!important;
    text-align:center!important}
.st-key-analysis_collection_button button:disabled,
.st-key-analysis_collection_start button:disabled {
    opacity:.55}
.st-key-collection_summary [data-testid="stMetric"] {
    min-height:106px;padding:18px 20px!important;background:#fff!important;
    border:1px solid #E3E8F0!important;border-radius:16px!important;
    box-shadow:0 2px 8px rgba(28,45,76,.03)}
.collection-table {background:#fff;border:1px solid #E3E8F0;border-radius:16px;
    box-shadow:0 2px 10px rgba(28,45,76,.035)}
.collection-table-head,.collection-table-row {display:grid;
    grid-template-columns:minmax(0,1fr) minmax(136px,180px);column-gap:20px;align-items:center}
.collection-table-head {background:#F4F6FA;color:#66758C;font-size:13px;font-weight:700;
    padding:14px 20px;border-radius:16px 16px 0 0}
.collection-table-row {min-height:70px;padding:15px 20px;border-top:1px solid #E9EDF3}
.collection-table-row:first-of-type {border-top:1px solid #E9EDF3}
.collection-title {color:#203452;font-size:14px;font-weight:650;line-height:1.55;
    overflow-wrap:anywhere;word-break:break-word}
.collection-reason {color:#778397;font-size:12px;line-height:1.5;margin-top:5px;
    overflow-wrap:anywhere}
.collection-badge {display:inline-flex;align-items:center;width:max-content;max-width:100%;
    padding:5px 11px;border-radius:999px;font-size:12px;font-weight:700;line-height:1.4;
    text-align:center;white-space:normal}
.collection-badge.target {background:#E6F5EB;color:#167347}
.collection-badge.excluded {background:#FDEBEC;color:#BB3B45}
.collection-badge.history {background:#EEF1F5;color:#5E697B}
.collection-badge.unknown {background:#FFF3DE;color:#946312}
.st-key-collection_analyze_button button {background:#3861F5!important;
    border-color:#3861F5!important;color:#fff!important;border-radius:10px!important;
    justify-content:center!important;height:40px!important}
.st-key-collection_analyze_button {max-width:190px;margin-left:auto}
.st-key-collection_analyze_button button:disabled {opacity:.55}
.st-key-collection_controls {background:#fff!important;border:1px solid #E3E8F0!important;
    border-radius:16px!important;padding:16px 20px!important;width:100%;box-sizing:border-box;
    margin-top:20px!important}
.st-key-collection_action_row [data-testid="stHorizontalBlock"] {align-items:center!important}
.collection-action-copy {line-height:1.45}
.collection-action-count {color:#203452;font-size:15px;font-weight:700}
.collection-action-note {color:#66758C;font-size:12px;margin-top:3px}
.collection-action-divider {height:1px;background:#E3E8F0;margin:12px 0 10px}
.st-key-collection_pagination [data-testid="stHorizontalBlock"] {align-items:center!important;gap:8px}
.st-key-collection_pagination [data-testid="stElementContainer"] {width:100%;margin:0;padding:0}
.st-key-collection_pagination [data-testid="stElementContainer"]:has(.collection-page-label) {
    display:flex;align-items:center;justify-content:center;height:40px}
.st-key-collection_pagination [data-testid="stMarkdownContainer"] {
    display:flex;align-items:center;justify-content:center;width:100%;height:40px;
    margin:0;padding:0}
.st-key-collection_pagination [data-testid="stMarkdownContainer"] p {margin:0;padding:0}
.st-key-collection_pagination button {height:40px!important;min-height:40px!important}
.collection-page-label {display:flex;align-items:center;justify-content:center;
    width:100%;height:40px;margin:0;padding:0;box-sizing:border-box;
    color:#53637A;font-size:14px;font-weight:700;white-space:nowrap}
@media (max-width:700px) {
    .collection-table-head,.collection-table-row {grid-template-columns:minmax(0,1fr) 120px;column-gap:12px}
    .collection-table-head,.collection-table-row {padding-left:14px;padding-right:14px}
}
.st-key-analysis_summary [data-testid="stMetric"],
.st-key-excluded_summary [data-testid="stMetric"] {
    background:var(--ui-surface)!important;border:1px solid var(--ui-line)!important;border-radius:10px!important}
.st-key-analysis_search input,
.st-key-analysis_status_filter [data-baseweb="select"] > div,
.st-key-excluded_search input,
.st-key-excluded_type_filter [data-baseweb="select"] > div {
    min-height:42px!important;background:var(--ui-surface)!important;color:var(--ui-ink)!important}
.st-key-analysis_notice_list,.st-key-final_review_table,.st-key-excluded_notice_list {
    background:var(--ui-surface);border:1px solid var(--ui-line);border-radius:10px;
    padding:8px 16px}
.st-key-analysis_notice_list .analysis-list-heading,
.st-key-excluded_notice_list .analysis-list-heading,
.st-key-final_review_table .analysis-list-heading {
    color:#8490A5;font-size:13px;font-weight:650}
.st-key-analysis_notice_list [class*="st-key-analysis_notice_row_"],
.st-key-excluded_notice_list [class*="st-key-excluded_notice_row_"],
.st-key-final_review_table [class*="st-key-final_review_row_"] {
    border-top:1px solid #E0E6F0;padding:12px 0}
.st-key-analysis_notice_list [class*="st-key-analysis_notice_name_"] button {
    display:flex!important;justify-content:flex-start!important;align-items:center!important;
    width:100%;height:auto;min-height:0;padding:0;border:0;
    background:transparent;color:var(--ui-ink)!important;font-weight:600;text-align:left!important;text-decoration:none;
    text-underline-offset:2px;white-space:normal;overflow-wrap:anywhere;
    line-height:1.5;box-shadow:none}
.st-key-analysis_notice_list [class*="st-key-analysis_notice_name_"] button:hover {
    color:var(--ui-ink)!important;background:transparent;text-decoration:underline}
.st-key-analysis_notice_list [class*="st-key-analysis_notice_name_"] button > div,
.st-key-analysis_notice_list [class*="st-key-analysis_notice_name_"] button [data-testid="stMarkdownContainer"] {
    flex:1;width:100%;text-align:left!important}
.st-key-analysis_notice_list [class*="st-key-analysis_notice_name_"] button p {
    width:100%;margin:0;color:inherit!important;font-weight:600;white-space:normal;
    overflow-wrap:anywhere;text-align:left!important}
.st-key-analysis_notice_list [class*="st-key-analysis_notice_row_"] [data-testid="stButton"] button,
.st-key-analysis_notice_list [class*="st-key-analysis_notice_row_"] [data-testid="stButton"] button * {
    justify-content:flex-start!important;text-align:left!important}
.st-key-analysis_notice_list [class*="st-key-analysis_notice_row_"] [data-testid="stButton"] button > div {
    flex:1 1 auto!important;width:100%!important}
.st-key-analysis_notice_list [class*="st-key-analysis_notice_name_"] button:hover p {
    text-decoration:underline}
.st-key-analysis_notice_list [class*="st-key-analysis_notice_row_"] .notice-meta {
    text-align:left}
.st-key-excluded_notice_list [class*="st-key-excluded_notice_name_"] button {
    width:100%;height:auto;min-height:0;padding:0;border:0;background:transparent;
    display:flex!important;align-items:center!important;justify-content:flex-start!important;
    color:var(--ui-ink)!important;font-size:14px;font-weight:600;line-height:1.5;
    text-align:left!important;white-space:normal;overflow-wrap:anywhere;box-shadow:none}
.st-key-excluded_notice_list [class*="st-key-excluded_notice_name_"] button > div,
.st-key-excluded_notice_list [class*="st-key-excluded_notice_name_"] button [data-testid="stMarkdownContainer"] {
    flex:1;width:100%;text-align:left!important}
.st-key-excluded_notice_list [class*="st-key-excluded_notice_name_"] button:hover {
    background:transparent;color:var(--ui-ink)!important;text-decoration:underline}
.st-key-excluded_notice_list [class*="st-key-excluded_notice_name_"] button p {
    width:100%;margin:0;color:inherit!important;font-size:14px;font-weight:600;text-align:left!important;
    white-space:normal;overflow-wrap:anywhere}
.st-key-excluded_notice_list [class*="st-key-excluded_notice_row_"] [data-testid="stButton"] button,
.st-key-excluded_notice_list [class*="st-key-excluded_notice_row_"] [data-testid="stButton"] button * {
    justify-content:flex-start!important;text-align:left!important}
.st-key-excluded_notice_list [class*="st-key-excluded_notice_row_"] [data-testid="stButton"] button > div {
    flex:1 1 auto!important;width:100%!important}
.st-key-excluded_notice_list [class*="st-key-excluded_notice_row_"] .notice-meta {
    text-align:left}
.st-key-excluded_notice_list .excluded-list-text {
    color:var(--ui-ink);font-size:13px;line-height:1.5;overflow-wrap:anywhere}
.st-key-excluded_notice_list .ui-chip.excluded-type-eligibility {background:#FDE8E5;color:#B42318}
.st-key-excluded_notice_list .ui-chip.excluded-type-hitl-one {background:#FFF0DB;color:#9A4D0A}
.st-key-excluded_notice_list .ui-chip.excluded-type-hitl-two {background:#F1E9FA;color:#6F3BA1}
.st-key-excluded_pagination,.st-key-analysis_pagination {margin-top:12px}
:is(.st-key-excluded_pagination,.st-key-analysis_pagination) [data-testid="stHorizontalBlock"] {
    width:200px;max-width:100%;margin:0 auto;align-items:center!important;gap:8px!important}
:is(.st-key-excluded_pagination,.st-key-analysis_pagination) [data-testid="stElementContainer"] {
    height:40px;margin:0;padding:0}
:is(.st-key-excluded_pagination,.st-key-analysis_pagination) [data-testid="stMarkdownContainer"] {
    width:100%;height:40px;display:flex;align-items:center;justify-content:center;
    margin:0;padding:0}
:is(.st-key-excluded_pagination,.st-key-analysis_pagination) button {
    width:40px!important;height:40px!important;min-height:40px!important;padding:0!important;
    background:#fff!important;border:1px solid var(--ui-line)!important;
    color:var(--ui-muted)!important;font-size:18px!important}
:is(.st-key-excluded_pagination,.st-key-analysis_pagination) .excluded-page-indicator {
    width:100%;height:40px;display:flex;align-items:center;justify-content:center;
    margin:0;padding:0;box-sizing:border-box;
    color:#53637A;font-size:14px;font-weight:600;white-space:nowrap}
.summary-tile {background:var(--ui-surface);border:1px solid var(--ui-line);
               border-radius:10px;padding:14px 16px;height:136px;box-sizing:border-box}
.summary-label {font-size:14px;color:var(--ui-muted);margin-bottom:9px}
.summary-value {font-size:22px;font-weight:650;line-height:1.3;overflow-wrap:anywhere}
.summary-note {font-size:12px;color:var(--ui-muted);margin-top:4px;overflow-wrap:anywhere}
.summary-row-gap {height:24px}
[data-testid="stSidebar"],[data-testid="stSidebarContent"] {
    background:#FFFFFF!important}
[data-testid="stSidebar"] {border-right:1px solid #E2E8F0}
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] {
    height:48px;min-height:48px;margin-bottom:0}
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
    margin-top:-32px}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {gap:8px}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"]:has(> .sidebar-brand, > .sidebar-group-label) {
    margin-bottom:0}
.sidebar-brand {display:flex;align-items:center;gap:10px;padding:8px 10px 16px;
                margin-bottom:6px;border-bottom:1px solid #E2E8F0;
                color:#1E293B;font-size:16px;font-weight:700;white-space:nowrap}
.sidebar-brand svg {width:20px;height:20px;flex:none;color:#3861F5}
[data-testid="stSidebar"] [data-testid="stButton"] button {
    position:relative;width:100%;min-height:44px;padding:8px 15px!important;
    justify-content:flex-start!important;align-items:center!important;text-align:left!important;
    border:0;border-radius:10px;background:transparent;color:#1E293B;
    box-shadow:none;font-size:14px;font-weight:600}
[data-testid="stSidebar"] [data-testid="stButton"] button p {
    position:absolute;left:46px;right:10px;top:50%;transform:translateY(-50%);margin:0;
    line-height:19px;font-size:14px;font-weight:600;color:inherit;
    white-space:nowrap}
[data-testid="stSidebar"] [data-testid="stButton"] button [data-testid="stIconMaterial"],
[data-testid="stSidebar"] [data-testid="stButton"] button .material-symbols-rounded {
    position:absolute;left:15px;top:50%;transform:translateY(-50%);
    color:#64748B;font-size:20px}
[data-testid="stSidebar"] [data-testid="stButton"] button:hover:not(:disabled):not([kind="primary"]) {
    background:#F8FAFC}
[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"] {
    background:#EAF0FF;color:#3861F5;font-weight:700;
    border-left:3px solid #3861F5}
[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"] p,
[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"] [data-testid="stIconMaterial"],
[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"] .material-symbols-rounded {
    color:#3861F5}
[data-testid="stSidebar"] [data-testid="stButton"] button:disabled {
    background:transparent;color:var(--ui-muted);opacity:.65}
.sidebar-group-label {display:block;color:#94A3B8;font-size:12px;font-weight:650;
                      line-height:18px;margin:0;padding:10px 12px 8px;
                      border-top:1px solid #E2E8F0}
.sidebar-group-label.first {padding-top:0;border-top:0}
.ui-chip {display:inline-block;padding:3px 9px;border-radius:999px;
          background:var(--ui-sidebar);color:var(--ui-ink);font-size:12px;font-weight:650;
          line-height:1.5;white-space:normal;overflow-wrap:anywhere}
.ui-chip.run {background:#e8eefc;color:#3568E8}
.ui-chip.wait {background:#fdf0cf;color:#8a5a00}
.ui-chip.done {background:#e3f4ea;color:#0f7a4b}
.ui-chip.hold {background:#f0f3f9;color:#64748b}
.ui-chip.stop {background:#fde8e5;color:#b42318}
.ui-chip.fail {background:#fde8e5;color:#b42318}
.stage-chip {display:inline-block;padding:3px 8px;border:1px solid var(--ui-line);
             border-radius:4px;background:var(--ui-sidebar);color:var(--ui-ink);font-size:12px;
             font-weight:650;line-height:1.5;overflow-wrap:anywhere}
.notice-title {font-size:19px;font-weight:700;line-height:1.4;overflow-wrap:anywhere}
.notice-meta,.panel-label {font-size:12px;color:var(--ui-muted);overflow-wrap:anywhere}
.panel-value {font-size:15px;font-weight:600;line-height:1.5;overflow-wrap:anywhere;
              margin:3px 0 14px}
[data-testid="stMarkdownContainer"] {overflow-wrap:anywhere}
[data-testid="stTextInput"] input,
[data-testid="stTextInput"] input:hover,
[data-testid="stTextInput"] input:focus {
    min-height:40px!important;background-color:var(--ui-surface)!important;color:var(--ui-ink)!important}
[data-testid="stTextInput"] input::placeholder {
    color:var(--ui-muted)!important;opacity:1}
[data-testid="stSelectbox"] [data-baseweb="select"],
[data-testid="stSelectbox"] [data-baseweb="select"] > div,
[data-testid="stSelectbox"] [data-baseweb="select"] > div > div,
[data-testid="stSelectbox"] [data-baseweb="select"] [data-baseweb="input"],
[data-testid="stSelectbox"] [data-baseweb="select"] [role="combobox"],
[data-testid="stSelectbox"] [data-baseweb="select"] [aria-haspopup="listbox"],
[data-testid="stSelectbox"] [data-baseweb="select"] > div:hover,
[data-testid="stSelectbox"] [data-baseweb="select"] > div:focus-within {
    background:var(--ui-surface)!important;color:var(--ui-ink)!important}
[data-testid="stSelectbox"] [data-baseweb="select"],
[data-testid="stSelectbox"] [data-baseweb="select"] > div {
    min-height:40px!important}
[data-testid="stSelectbox"] [data-baseweb="select"] * {
    color:var(--ui-ink)!important;-webkit-text-fill-color:var(--ui-ink)!important}
[data-testid="stSelectbox"] [data-baseweb="select"] svg {
    color:#8490A5!important;fill:#8490A5!important}
[data-baseweb="popover"],
[data-baseweb="popover"] > div,
[data-baseweb="menu"],
[data-baseweb="popover"] [role="listbox"],
[data-baseweb="popover"] [role="option"],
[data-baseweb="popover"] [role="option"] > div,
[data-baseweb="popover"] [role="option"]:hover,
[data-baseweb="popover"] [role="option"]:hover > div,
[data-baseweb="popover"] [role="option"][aria-selected="true"],
[data-baseweb="popover"] [role="option"][aria-selected="true"] > div {
    background-color:#fff!important;color:var(--ui-muted)!important}
[data-testid="stMain"] [data-testid="stTab"][data-selected="true"] {
    color:#3861F5}
[data-testid="stMain"] [data-testid="stTab"][data-selected="true"]
    .react-aria-SelectionIndicator {background-color:#3861F5}
[data-testid="stMain"] [data-testid="stRadioOption"][data-selected="true"]
    > div > div:first-child {background-color:#3861F5;border-color:#3861F5}
[data-testid="stMain"] [data-testid="stCheckbox"][data-selected="true"]
    > label > div:first-of-type {background-color:#3861F5;border-color:#3861F5}
@media(max-width:700px){.block-container{padding-right:1rem;padding-bottom:3rem;padding-left:1rem}}
</style>
""", unsafe_allow_html=True)

# -----------------------------
# 세션 상태
# -----------------------------
if st.session_state.get("page") not in {
    "analysis_list", "detail", "human_review_list", "human_review_detail", "final_review", "excluded_list"
}:
    st.session_state.page = "analysis_list"

if "selected_bid" not in st.session_state:
    st.session_state.selected_bid = None

if "selected_bid_order" not in st.session_state:
    st.session_state.selected_bid_order = "000"

if "selected_notice" not in st.session_state:
    st.session_state.selected_notice = None

if "detail_return_page" not in st.session_state:
    st.session_state.detail_return_page = "analysis_list"

if "show_collection_form" not in st.session_state:
    st.session_state.show_collection_form = False

if "collection_result" not in st.session_state:
    st.session_state.collection_result = None

if "collection_settings" not in st.session_state:
    st.session_state.collection_settings = {}

if "collection_page" not in st.session_state:
    st.session_state.collection_page = 1

if "collection_last_page" not in st.session_state:
    st.session_state.collection_last_page = None

if "collection_query" not in st.session_state:
    st.session_state.collection_query = None

if "collection_running" not in st.session_state:
    st.session_state.collection_running = False

if "collection_requested_page" not in st.session_state:
    st.session_state.collection_requested_page = None

if "collection_page_notice" not in st.session_state:
    st.session_state.collection_page_notice = None

if "analysis_start_results" not in st.session_state:
    st.session_state.analysis_start_results = []

if "analysis_start_running" not in st.session_state:
    st.session_state.analysis_start_running = False

if "analysis_start_pending" not in st.session_state:
    st.session_state.analysis_start_pending = None

if "human_review_tracking" not in st.session_state:
    st.session_state.human_review_tracking = {}

if "excluded_page" not in st.session_state:
    st.session_state.excluded_page = 1

if "excluded_filter_snapshot" not in st.session_state:
    st.session_state.excluded_filter_snapshot = None

if "analysis_page" not in st.session_state:
    st.session_state.analysis_page = 1

if "analysis_filter_snapshot" not in st.session_state:
    st.session_state.analysis_filter_snapshot = None


STATUS_LABELS = {
    "RUNNING": "분석 중",
    "WAITING_HUMAN": "참가 자격 확인 대기",
    "FINAL_REVIEW_PENDING": "최종 검토 대기",
    "EARLY_EXIT": "조기 종료",
    "DONE": "분석 완료",
    "FAILED": "실패",
    "final_proceed": "정밀 검토 진행 결정",
    "final_hold": "최종 결정 보류",
    "final_excluded": "제외 결정",
}
ACTIVE_WORKFLOWS = {"analyzing", "resumed", "reanalyzing"}
FINAL_WORKFLOW_STATUSES = {"final_proceed", "final_hold", "final_excluded"}
FINAL_DECISION_STATUSES = {
    "proceed": "final_proceed",
    "hold": "final_hold",
    "exclude": "final_excluded",
}
WORKFLOW_LABELS = {
    "analyzing": "분석 중", "resumed": "분석 재개 중",
    "reanalyzing": "재분석 중", "completed": "분석 완료",
    "human_review_required": "참가 자격 확인 대기", "stopped": "조기 종료",
    "final_proceed": "정밀 검토 진행 결정",
    "final_hold": "최종 결정 보류",
    "final_excluded": "제외 결정",
    "failed": "실패",
}
STAGE_LABELS = {
    "ELIGIBILITY": "자격 확인",
    "RFP_ANALYSIS": "제안요청서 분석",
    "FITNESS": "적합도 검토",
}
DISPLAY_LABELS = {
    "NO_FIELD": "칸 없음",
    "ELIGIBLE": "가능", "INELIGIBLE": "불가", "NEEDS_CHECK": "확인 필요",
    "PENDING": "대기", "SKIPPED": "미수행",
    "HIGH": "높음", "MEDIUM": "보통", "LOW": "낮음",
    "MET": "충족", "NOT_MET": "미충족",
    "RECOMMEND_REVIEW": "정밀 검토 권장", "HOLD": "보류",
    "RECOMMEND_EXCLUDE": "제외 권장",
    "SCREEN": "나라장터 화면", "NOTICE_DOC": "공고문", "RFP": "제안요청서",
    "FILE_NAME": "파일명", "HUMAN": "담당자 자격 확인",
    "BID_RESULT": "개찰 결과", "HEADER": "문서 머리말",
    "MATCH": "일치", "MISMATCH": "불일치",
    "DOC_PRIORITY": "공고문 기준", "UNVERIFIABLE": "확인 불가",
    "JUDICIAL": "사법·수사 분야", "AI_INTELLIGENT": "AI·지능형 분야",
    "ISP_ISMP": "ISP·ISMP 계획수립", "NON_SW": "SW가 아닌 용역",
    "SUCCESS": "성공", "FAILED": "실패", "ETC": "기타",
}
HUMAN_REVIEW_LABELS = {
    "NEEDS_CHECK": "확인 필요",
    "PENDING": "판정 대기",
    "MISMATCH": "화면·공고문 불일치",
    "UNVERIFIABLE": "근거 확인 불가",
    "MATCH": "일치",
}
RULE_FLAG_LABELS = {
    "CHECK_INFORMATIZATION_CONTEXT": "정보화사업 여부 추가 확인",
    "SCREEN_FIELD_UNCERTAIN": "나라장터 화면값 추가 확인",
    "CHECK_REBID_LARGE_COMPANY_EXCEPTION": "재공고 대기업 참여 예외 확인",
    "CHECK_LARGE_COMPANY_RESTRICTION": "대기업 참여제한 조건 확인",
}
HUMAN_DECISION_VALUES = {
    "자격 확인 후 진행": "continue",
    "판단 보류": "hold",
    "참여 불가": "exclude",
}
HUMAN_DECISION_LABELS = {
    "continue": "자격 확인 후 진행",
    "hold": "판단 보류",
    "exclude": "참여 불가",
}
FINAL_DECISION_LABELS = {
    "proceed": "정밀 검토 진행",
    "hold": "보류",
    "exclude": "제외",
}
HUMAN_REVIEW_SUCCESS_MESSAGES = {
    "continue": "담당자 자격 확인 결과가 저장되었습니다. 후속 분석을 시작합니다.",
    "hold": "판단 보류로 저장되었습니다. 담당자 확인 대기 상태를 유지합니다.",
    "exclude": "참여 불가 결과가 저장되었습니다. 제외 처리를 진행합니다.",
}


def shown(value):
    return str(value) if value is not None and value != "" else "-"


def display(value):
    if value is None or value == "":
        return "-"
    return DISPLAY_LABELS.get(value, shown(value)) if isinstance(value, str) else shown(value)


def collection_total_pages(result):
    try:
        total_count = int(result["total_count"])
        page_size = int(result["page_size"])
    except (KeyError, TypeError, ValueError):
        return None
    if total_count < 0 or page_size <= 0:
        return None
    return math.ceil(total_count / page_size)


def display_text(value):
    """Translate raw screen codes only at the presentation boundary."""
    return re.sub(r"\bNO_FIELD\b", "칸 없음", shown(value))


def evidence_location(evidence):
    """Prefer the backend's location label; a bare number has no known unit."""
    label = evidence.get("label")
    if label:
        return re.sub(r"\bp\.(\d+)\b", lambda match: f"{match.group(1)}페이지", label)
    page = evidence.get("page")
    return shown(page) if page is not None else "위치 미확인"


def ai_opinion_view(opinion, status=None, fitness=None, eligibility=None):
    if opinion != "HOLD":
        return display(opinion), None
    if status == "WAITING_HUMAN":
        return "자격 확인 필요", None
    if status != "DONE":
        return "보류", None
    if (eligibility or {}).get("unconfirmed"):
        return "추가 검토", "참가 자격 미확정"
    grade = (fitness or {}).get("opinion")
    return "추가 검토", f"적합도 {display(grade)}" if grade else None


def human_review_display(value):
    return HUMAN_REVIEW_LABELS.get(value, display(value))


def human_decision_display(value):
    return HUMAN_DECISION_LABELS.get(value, display(value))


def final_decision_display(value):
    return FINAL_DECISION_LABELS.get(value, display(value))


def final_review_eligible(detail):
    """UI-only gate; the backend does not enforce HITL ② eligibility."""
    result = detail.get("result") or {}
    return final_review_ready(result.get("status"), detail.get("workflow_status"))


def final_review_ready(status, workflow):
    return status == "DONE" and workflow in {"completed", *FINAL_WORKFLOW_STATUSES}


def format_date(value):
    if not value:
        return "-"
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).strftime("%Y.%m.%d %H:%M")
    except ValueError:
        return shown(value)


SEOUL_TZ = ZoneInfo("Asia/Seoul")


def format_excluded_updated_at(value):
    """제외 목록의 SQLite UTC 갱신 시각을 KST로 표시한다."""
    if not value:
        return "-"
    try:
        updated = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return shown(value)
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    return updated.astimezone(SEOUL_TZ).strftime("%Y-%m-%d %H:%M:%S")


def parse_deadline(value):
    if not value:
        return None
    try:
        deadline = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if deadline.tzinfo is None:
        return deadline.replace(tzinfo=SEOUL_TZ)
    return deadline.astimezone(SEOUL_TZ)


def deadline_state(value, now=None):
    deadline = parse_deadline(value)
    if deadline is None:
        return {"label": "-", "urgent": False, "expired": False}
    current = now or datetime.now(SEOUL_TZ)
    remaining = deadline - current
    if remaining.total_seconds() < 0:
        return {"label": "기한 경과", "urgent": False, "expired": True}
    days = max(0, (deadline.date() - current.date()).days)
    return {"label": f"D-{days}", "urgent": remaining <= timedelta(days=3), "expired": False}


def format_amount(value):
    return f"{value:,}원" if isinstance(value, (int, float)) and not isinstance(value, bool) else "-"


def format_amount_compact(value):
    if not isinstance(value, int) or isinstance(value, bool):
        return "-"
    sign = "-" if value < 0 else ""
    amount = abs(value)
    eok, remainder = divmod(amount, 100_000_000)
    man = remainder // 10_000
    if eok and man:
        return f"{sign}{eok:,}억 {man:,}만원"
    if eok:
        return f"{sign}{eok:,}억원"
    if man:
        return f"{sign}{man:,}만원"
    return f"{sign}{amount:,}원"


def valid_http_url(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlparse(value.strip())
    except ValueError:
        return None
    return value.strip() if parsed.scheme in {"http", "https"} and parsed.netloc else None


def info_value(value):
    return "정보 없음" if value is None or value == "" else str(value)


def status_label(status):
    return STATUS_LABELS.get(status, shown(status))


def stage_label(stage):
    return STAGE_LABELS.get(stage, shown(stage))


def badge(value, status=None):
    tone = {"RUNNING": "run", "WAITING_HUMAN": "wait", "DONE": "done",
            "FINAL_REVIEW_PENDING": "wait",
            "EARLY_EXIT": "stop", "FAILED": "fail", "final_proceed": "done",
            "final_hold": "hold", "final_excluded": "stop"}.get(status, "")
    return f'<span class="ui-chip {tone}">{html.escape(shown(value))}</span>'


def ai_opinion_badge(opinion, status=None, fitness=None, eligibility=None):
    tone = {
        "RECOMMEND_REVIEW": "RUNNING",
        "HOLD": "WAITING_HUMAN",
        "RECOMMEND_EXCLUDE": "FAILED",
    }.get(opinion)
    label, note = ai_opinion_view(opinion, status, fitness, eligibility)
    return badge(label, tone) + (f' <span class="ai-opinion-note">{html.escape(note)}</span>' if note else "")


def status_badge(status):
    return badge(status_label(status), status)


def stage_chip(stage):
    return f'<span class="stage-chip">{html.escape(stage_label(stage))}</span>'


def panel_field(label, value, status=None):
    st.markdown(
        f'<div class="panel-label">{html.escape(label)}</div>'
        f'<div class="panel-value">{badge(value, status) if status else html.escape(shown(value))}</div>',
        unsafe_allow_html=True,
    )


def panel_stage(label, stage):
    st.markdown(
        f'<div class="panel-label">{html.escape(label)}</div>'
        f'<div class="panel-value">{stage_chip(stage)}</div>',
        unsafe_allow_html=True,
    )


def panel_status(label, status):
    st.markdown(
        f'<div class="panel-label">{html.escape(label)}</div>'
        f'<div class="panel-value">{status_badge(status)}</div>',
        unsafe_allow_html=True,
    )


def status_of(item):
    workflow = item.get("workflow_status")
    if workflow in ACTIVE_WORKFLOWS:
        return "RUNNING"
    final_decision = item.get("final_decision")
    if isinstance(final_decision, dict):
        final_decision = final_decision.get("decision")
    if final_decision in FINAL_DECISION_STATUSES:
        return FINAL_DECISION_STATUSES[final_decision]
    if workflow in FINAL_WORKFLOW_STATUSES:
        return workflow
    status = item.get("status")
    if final_review_ready(status, workflow):
        return "FINAL_REVIEW_PENDING"
    if status:
        return status
    if workflow in STATUS_LABELS:
        return workflow
    return {
        "human_review_required": "WAITING_HUMAN",
        "completed": "DONE",
        "stopped": "EARLY_EXIT",
        "failed": "FAILED",
    }.get(workflow)


HUMAN_REVIEW_TERMINAL_STATUSES = {"DONE", "FAILED", "EARLY_EXIT"}


def human_review_process_status(detail):
    """Human Review 재개 직후의 이전 WAITING_HUMAN 결과보다 workflow 상태를 우선한다."""
    workflow = detail.get("workflow_status")
    if workflow in ACTIVE_WORKFLOWS:
        return "RUNNING"
    terminal_workflow_status = {
        "completed": "DONE",
        "stopped": "EARLY_EXIT",
        "failed": "FAILED",
    }.get(workflow)
    if terminal_workflow_status:
        return terminal_workflow_status
    result = detail.get("result") or {}
    progress = detail.get("progress") or {}
    return status_of({
        "status": result.get("status") or progress.get("status"),
        "workflow_status": workflow,
    })


def human_review_process_stage(detail):
    result = detail.get("result") or {}
    progress = detail.get("progress") or {}
    return progress.get("stage") or result.get("stage")


def update_human_review_tracking(tracking, detail):
    tracking["detail"] = detail
    tracking["status"] = human_review_process_status(detail)
    tracking["stage"] = human_review_process_stage(detail)
    tracking["error"] = None
    if tracking["status"] in HUMAN_REVIEW_TERMINAL_STATUSES:
        tracking["active"] = False
    elif tracking.get("decision") in {"continue", "exclude"}:
        tracking["active"] = True
    return tracking


def is_analysis_complete(status):
    return status in {"DONE", "FINAL_REVIEW_PENDING", *FINAL_WORKFLOW_STATUSES}


def matches_status_filter(item, selected):
    if selected == "전체":
        return True
    return status_label(status_of(item)) == selected


def excluded_type_from_detail(item, detail):
    """현재 저장 상태와 결과가 일치할 때만 제외 유형을 확정한다."""
    workflow = item.get("workflow_status")
    if detail.get("workflow_status") != workflow:
        return None
    final_decision = detail.get("final_decision") or {}
    if workflow == "final_excluded":
        return "HITL ②" if final_decision.get("decision") == "exclude" else None
    if workflow != "stopped" or final_decision.get("decision") == "exclude":
        return None
    result = detail.get("result") or {}
    eligibility = result.get("eligibility") or {}
    if result.get("status") != "EARLY_EXIT" or eligibility.get("overall") != "INELIGIBLE":
        return None
    embedded_review = eligibility.get("human_review")
    if embedded_review is None:
        return "자격 미충족"
    if (isinstance(embedded_review, dict)
            and embedded_review.get("verdict") == "INELIGIBLE"
            and (detail.get("human_review") or {}).get("decision") == "exclude"):
        return "HITL ①"
    return None


def load_excluded_notices():
    """목록 전체를 읽고 현재 제외 후보만 상세 조회한다."""
    candidates = []
    offset = 0
    while True:
        page = get_analysis_list(limit=50, offset=offset).get("items")
        if not isinstance(page, list) or any(not isinstance(item, dict) for item in page):
            raise ValueError("분석 목록 응답을 확인할 수 없습니다.")
        candidates.extend(page)
        offset += len(page)
        if len(page) < 50:
            break

    excluded = []
    uncertain = 0
    seen = set()
    for item in candidates:
        if item.get("workflow_status") not in {"stopped", "final_excluded"}:
            continue
        bid_no, bid_order = item.get("bid_no"), item.get("bid_order")
        if not bid_no or bid_order is None:
            uncertain += 1
            continue
        key = (str(bid_no), str(bid_order))
        if key in seen:
            continue
        seen.add(key)
        try:
            detail = get_analysis(*key)
        except APIError:
            uncertain += 1
            continue
        if not isinstance(detail, dict):
            uncertain += 1
            continue
        excluded_type = excluded_type_from_detail(item, detail)
        if excluded_type is None:
            uncertain += 1
            continue
        excluded.append({**item, "excluded_type": excluded_type})
    return excluded, uncertain


def analysis_start_error(exc):
    prefix = {
        409: "규칙 필터 재검사 결과 자동 제외되었거나 이미 분석이 진행 중입니다.",
        404: "나라장터에서 해당 공고를 찾을 수 없습니다.",
        422: "분석 요청 형식이 올바르지 않습니다.",
        500: "Backend에서 분석 시작 처리 중 오류가 발생했습니다.",
    }.get(exc.status_code, "Backend 서버에 연결할 수 없습니다."
          if exc.status_code is None else "분석 시작 요청에 실패했습니다.")
    detail = str(exc)
    return prefix if not detail or detail in prefix else f"{prefix} {detail}"


def verify_analysis_start(bid_no, bid_order):
    """POST 응답이 불확실할 때 저장 상태만 GET으로 확인한다."""
    try:
        detail = get_analysis(bid_no, bid_order)
    except APIError:
        return None
    return detail if detail.get("workflow_status") or detail.get("result") else None


def analysis_start_state(detail):
    return human_review_process_status(detail)


def human_review_error(exc):
    prefix = {
        404: "해당 공고의 분석 결과를 찾을 수 없습니다.",
        409: "현재 상태에서는 담당자 자격 확인을 처리할 수 없습니다.",
        422: "담당자 자격 확인 요청 형식이 올바르지 않습니다.",
        500: "Backend에서 담당자 자격 확인 처리 중 오류가 발생했습니다.",
    }.get(exc.status_code, "Backend 서버에 연결할 수 없습니다."
          if exc.status_code is None else "담당자 자격 확인 결과 저장에 실패했습니다.")
    detail = str(exc)
    return prefix if not detail or detail in prefix else f"{prefix} {detail}"


def show_evidence(evidence):
    if not isinstance(evidence, dict):
        return
    with st.expander("근거 보기"):
        st.write(f"근거 위치: {evidence_location(evidence)}")
        st.write(f"출처: {display(evidence.get('source'))}")
        st.write(f"파일 ID: {shown(evidence.get('file_id'))}")
        st.write(f"원문: {shown(evidence.get('quote'))}")
        if evidence.get("verified") is False:
            st.warning("원문 검증 실패")


def show_text_item(label, item):
    if isinstance(item, dict):
        st.markdown(f"**{label}**  \n{shown(item.get('text'))}")
        show_evidence(item.get("evidence"))
    else:
        st.markdown(f"**{label}**  \n기재 없음")


def show_attachment(attachment):
    st.write(
        f"첨부: {shown(attachment.get('file_name'))} · "
        f"처리 상태: {display(attachment.get('parse_status'))}"
    )
    st.caption(
        " · ".join([
            f"문서 종류: {display(attachment.get('kind'))}",
            f"페이지 수: {info_value(attachment.get('page_count'))}",
        ])
    )
    if attachment.get("fail_reason"):
        st.warning(f"파싱 실패 사유: {attachment['fail_reason']}")
    attachment_url = valid_http_url(attachment.get("url"))
    if attachment_url:
        st.markdown(f"[첨부파일 원본 열기]({attachment_url})")


# -----------------------------
# 페이지 이동 함수
# -----------------------------
def go_analysis_list():
    st.session_state.page = "analysis_list"
    st.session_state.selected_bid = None
    st.session_state.selected_notice = None
    st.session_state.show_collection_form = False
    st.session_state.collection_result = None
    st.session_state.collection_query = None
    st.session_state.collection_page = 1
    st.session_state.collection_last_page = None
    st.session_state.collection_requested_page = None
    st.session_state.collection_page_notice = None
    st.session_state.analysis_start_results = []
    st.session_state.analysis_start_pending = None
    st.session_state.analysis_start_running = False


def queue_analysis_start(targets):
    st.session_state.analysis_start_pending = list(targets)
    st.session_state.analysis_start_running = True


def go_human_review_list():
    st.session_state.page = "human_review_list"
    st.session_state.selected_bid = None
    st.session_state.selected_notice = None


def go_final_review():
    st.session_state.page = "final_review"
    st.session_state.selected_bid = None
    st.session_state.selected_notice = None


def go_excluded_list():
    st.session_state.page = "excluded_list"
    st.session_state.selected_bid = None
    st.session_state.selected_notice = None


def go_human_review_detail(item):
    st.session_state.page = "human_review_detail"
    st.session_state.selected_bid = item["bid_no"]
    st.session_state.selected_bid_order = item.get("bid_order") or "000"
    st.session_state.selected_notice = item


def go_detail(item, return_page="analysis_list"):
    st.session_state.page = "detail"
    st.session_state.detail_return_page = return_page
    st.session_state.selected_bid = item["bid_no"]
    st.session_state.selected_bid_order = item.get("bid_order") if item.get("bid_order") is not None else "000"
    st.session_state.selected_notice = item


@st.fragment(run_every=5)
def show_running_list_status(item, stage_slot, status_slot):
    """목록의 실행 중인 공고 한 건만 조회한다."""
    bid_no = item.get("bid_no")
    bid_order = item.get("bid_order") or "000"
    key = f"list_status_checked_{bid_no}_{bid_order}"
    now = monotonic()
    stage = item.get("stage")
    if now - st.session_state.get(key, now) >= 4.5:
        try:
            detail = get_analysis(bid_no, bid_order)
            status = analysis_start_state(detail)
            if status in {"WAITING_HUMAN", "DONE", "FAILED", "EARLY_EXIT"}:
                if st.session_state.page == "analysis_list":
                    st.rerun(scope="app")
                return
            stage = (detail.get("progress") or {}).get("stage") or stage
            st.session_state[key] = now
        except APIError:
            st.caption("상태 조회 지연 · 다음 주기에 재조회")
    else:
        st.session_state[key] = now
    stage_slot.markdown(stage_chip(stage), unsafe_allow_html=True)
    with status_slot.container():
        st.markdown(status_badge("RUNNING"), unsafe_allow_html=True)
        st.caption("분석 진행 중...")


@st.fragment(run_every=5)
def monitor_hidden_running(items):
    """검색·필터로 숨은 실행 중 공고도 중복 조회 없이 추적한다."""
    now = monotonic()
    for item in items:
        bid_no = item.get("bid_no")
        bid_order = item.get("bid_order") or "000"
        key = f"list_status_checked_{bid_no}_{bid_order}"
        if now - st.session_state.get(key, now) < 4.5:
            st.session_state[key] = now
            continue
        try:
            detail = get_analysis(bid_no, bid_order)
        except APIError:
            continue
        st.session_state[key] = now
        if analysis_start_state(detail) in {"WAITING_HUMAN", "DONE", "FAILED", "EARLY_EXIT"}:
            if st.session_state.page == "analysis_list":
                st.rerun(scope="app")
            return


@st.fragment(run_every=5)
def show_running_detail_status(bid_no, bid_order, initial_detail):
    """상세 화면의 진행 정보만 다시 그린다."""
    key = f"detail_status_checked_{bid_no}_{bid_order}"
    now = monotonic()
    detail = initial_detail
    if now - st.session_state.get(key, now) >= 4.5:
        try:
            detail = get_analysis(bid_no, bid_order)
            status = analysis_start_state(detail)
            if status in {"WAITING_HUMAN", "DONE", "FAILED", "EARLY_EXIT"}:
                if (st.session_state.page == "detail"
                        and st.session_state.selected_bid == bid_no
                        and st.session_state.selected_bid_order == bid_order):
                    st.rerun(scope="app")
                return
            st.session_state[key] = now
        except APIError:
            st.caption("상태 조회 지연 · 다음 주기에 재조회")
    else:
        st.session_state[key] = now
    progress = detail.get("progress") or {}
    st.write("분석 진행 중...")
    st.write(f"현재 단계: {stage_label(progress.get('stage'))}")
    if progress.get("message"):
        st.write(f"진행 내용: {progress['message']}")


@st.fragment(run_every=5)
def show_human_review_progress(result_key, bid_no, bid_order):
    tracking = st.session_state.human_review_tracking.get(result_key)
    if not tracking:
        return

    with st.container(border=True):
        st.subheader("담당자 판단 처리 상태")
        refresh_clicked = st.button(
            "상태 새로고침",
            key=f"human_review_refresh_{result_key}",
        )
        now = monotonic()
        last_checked_at = tracking.get("last_checked_at", 0.0)
        should_refresh = refresh_clicked or (
            tracking.get("active", False) and now - last_checked_at >= 4.5
        )
        if should_refresh:
            try:
                refreshed = get_analysis(bid_no, bid_order)
                update_human_review_tracking(tracking, refreshed)
                tracking["last_checked_at"] = now
            except APIError as exc:
                tracking["active"] = False
                tracking["error"] = str(exc)

        st.session_state.human_review_tracking[result_key] = tracking
        decision = tracking.get("decision")
        status = tracking.get("status")
        stage = tracking.get("stage")
        detail = tracking.get("detail") or {}
        progress = detail.get("progress") or {}

        if tracking.get("request_id"):
            st.caption(f"요청 ID: {tracking['request_id']}")
        if tracking.get("error"):
            st.error(f"상태 조회에 실패했습니다. {tracking['error']}")
            st.caption("자동 상태 조회를 중단했습니다. 상태 새로고침으로 다시 확인할 수 있습니다.")
            return

        if decision == "hold":
            st.success("판단 보류 결과가 저장되었습니다.")
            st.info("담당자 확인 대기 상태를 유지합니다. 분석은 자동으로 재개되지 않습니다.")
            return

        if decision == "continue":
            if status == "DONE":
                st.success("후속 분석이 완료되었습니다.")
                if st.button("분석 결과 보기", key=f"human_review_result_{result_key}"):
                    result_notice = (detail.get("result") or {}).get("notice")
                    go_detail({
                        "bid_no": bid_no,
                        "bid_order": bid_order,
                        **(result_notice if isinstance(result_notice, dict) else {}),
                    })
                    st.rerun(scope="app")
                return
            if status == "FAILED":
                failure = detail.get("error") or (detail.get("result") or {}).get("error")
                if isinstance(failure, dict):
                    failure = failure.get("message")
                st.error(f"후속 분석에 실패했습니다. {shown(failure)}")
                return
            st.info("담당자 판단이 저장되어 후속 분석을 재개하고 있습니다.")
            if stage == "RFP_ANALYSIS":
                st.write("제안요청서 분석을 진행하고 있습니다.")
            else:
                st.write(f"현재 단계: {stage_label(stage)}")
        elif decision == "exclude":
            if status == "EARLY_EXIT":
                st.success("참여 불가 처리가 완료되었습니다.")
                st.caption("후속 제안요청서 분석은 수행되지 않았습니다.")
                return
            if status == "FAILED":
                failure = detail.get("error") or (detail.get("result") or {}).get("error")
                if isinstance(failure, dict):
                    failure = failure.get("message")
                st.error(f"조기 종료 처리에 실패했습니다. {shown(failure)}")
                return
            st.info("참여 불가에 따른 조기 종료를 처리하고 있습니다.")
            st.caption("후속 제안요청서 분석은 수행하지 않습니다.")

        if status:
            st.markdown(status_badge(status), unsafe_allow_html=True)
        if progress.get("message"):
            st.caption(progress["message"])


# -----------------------------
# 공통 Header와 왼쪽 Navigation
# -----------------------------
try:
    backend_healthy = health_check().get("status") == "ok"
except APIError:
    backend_healthy = False

with st.container(key="top_header"):
    brand, health = st.columns([5, 1.4], vertical_alignment="center")
    brand.markdown(
        '<div class="app-brand">'
        '<span class="app-title">입찰공고 1차 검토</span>'
        '<span class="app-subtitle">나라장터 공공 SW 사업</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    with health:
        label = "Backend 연결됨" if backend_healthy else "Backend 연결 안 됨"
        health.markdown(
            '<div class="backend-badge-wrap">'
            f'<span class="backend-badge {"ok" if backend_healthy else ""}">{label}</span>'
            '</div>',
            unsafe_allow_html=True,
        )
if not backend_healthy:
    st.warning("Backend 서버에 연결할 수 없습니다. FastAPI 서버 실행 상태를 확인해주세요.")

with st.sidebar:
    st.markdown(
        '<div class="sidebar-brand">'
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M4 6h16M4 12h16M4 18h16"/></svg>'
        '<span>입찰공고 1차 검토</span></div>',
        unsafe_allow_html=True,
    )
    st.markdown('<div class="sidebar-group-label first">공고 목록</div>', unsafe_allow_html=True)
    if st.button("공고 분석 목록", key="sidebar_analysis", icon=":material/view_list:", use_container_width=True,
                 type="primary" if st.session_state.page in ("analysis_list", "detail") else "secondary"):
        go_analysis_list()
        st.rerun()
    if st.button("제외 공고 목록", key="sidebar_excluded", icon=":material/do_not_disturb_on:", use_container_width=True,
                 type="primary" if st.session_state.page == "excluded_list" else "secondary"):
        go_excluded_list()
        st.rerun()
    st.markdown('<div class="sidebar-group-label">담당자 검토</div>', unsafe_allow_html=True)
    if st.button("참가 자격 확인", key="sidebar_human_review", icon=":material/assignment_turned_in:", use_container_width=True,
                 type="primary" if st.session_state.page in
                 ("human_review_list", "human_review_detail") else "secondary"):
        go_human_review_list()
        st.rerun()
    if st.button("최종 검토 및 결정", key="sidebar_final_review", icon=":material/check_circle:", use_container_width=True,
                 type="primary" if st.session_state.page == "final_review" else "secondary"):
        go_final_review()
        st.rerun()


# =========================================================
# UI01. 공고 분석 목록
# =========================================================
if st.session_state.page == "analysis_list":

    title_col, action_col = st.columns([5, 1], vertical_alignment="bottom")

    with title_col:
        st.header("공고 분석 목록")
        st.caption("수집된 공고와 현재 분석 상태를 확인합니다.")

    with action_col:
        if st.button(
            "공고 수집",
            key="analysis_collection_button",
            use_container_width=True,
            disabled=not backend_healthy or st.session_state.collection_running,
        ):
            st.session_state.show_collection_form = True
            st.rerun()

    list_available = backend_healthy
    try:
        items = []
        offset = 0
        while backend_healthy:
            page = get_analysis_list(limit=50, offset=offset).get("items")
            if not isinstance(page, list):
                raise ValueError("분석 목록 응답을 확인할 수 없습니다.")
            items.extend(page)
            offset += len(page)
            if len(page) < 50:
                break
    except (APIError, ValueError) as exc:
        st.error(str(exc))
        list_available = False
        items = []

    if st.session_state.show_collection_form:
        with st.container(border=True):
            st.subheader("공고 수집 설정")
            st.caption("나라장터 등록일시를 기준으로 공고를 조회하고 규칙 필터를 적용합니다.")
            today = datetime.now(SEOUL_TZ).date()
            saved_settings = st.session_state.collection_settings
            with st.form("collection_form"):
                start_date_col, start_time_col, end_date_col, end_time_col = st.columns(4)
                start_date = start_date_col.date_input("시작 날짜", value=saved_settings.get("start_date", today))
                start_time = start_time_col.time_input("시작 시간", value=saved_settings.get("start_time", time(0, 0)))
                end_date = end_date_col.date_input("종료 날짜", value=saved_settings.get("end_date", today))
                end_time = end_time_col.time_input("종료 시간", value=saved_settings.get("end_time", time(23, 59)))
                cancel_col, submit_col = st.columns([1, 1])
                cancelled = cancel_col.form_submit_button("취소", use_container_width=True)
                submitted = submit_col.form_submit_button(
                    "수집 시작",
                    type="primary",
                    key="analysis_collection_start",
                    use_container_width=True,
                    disabled=st.session_state.collection_running,
                )

            if cancelled or submitted:
                st.session_state.collection_settings = {
                    "start_date": start_date,
                    "start_time": start_time,
                    "end_date": end_date,
                    "end_time": end_time,
                }
            if cancelled:
                st.session_state.show_collection_form = False
                st.rerun()

            if submitted:
                try:
                    start_at = datetime.combine(start_date, start_time)
                    end_at = datetime.combine(end_date, end_time)
                    if start_at > end_at:
                        st.error("시작 일시는 종료 일시보다 늦을 수 없습니다.")
                    else:
                        begin_dt = start_at.strftime("%Y%m%d%H%M")
                        end_dt = end_at.strftime("%Y%m%d%H%M")
                        st.session_state.collection_running = True
                        try:
                            with st.spinner("나라장터 공고를 수집하고 규칙 필터를 적용하고 있습니다."):
                                collection_result = run_collection_pipeline(
                                    begin_dt=begin_dt,
                                    end_dt=end_dt,
                                    page_no=1,
                                    num_of_rows=20,
                                )
                            st.session_state.collection_result = collection_result
                            st.session_state.collection_query = (begin_dt, end_dt)
                            st.session_state.collection_page = 1
                            total_pages = collection_total_pages(collection_result)
                            st.session_state.collection_last_page = (
                                total_pages if total_pages is not None
                                else (1 if len(collection_result.get("items") or []) < 20 else None)
                            )
                            st.session_state.collection_requested_page = None
                            st.session_state.collection_page_notice = None
                            st.session_state.analysis_start_results = []
                            st.session_state.analysis_start_pending = None
                            st.session_state.show_collection_form = False
                            st.success("공고 수집과 규칙 필터 적용이 완료되었습니다.")
                        except APIError as exc:
                            st.error(str(exc))
                        finally:
                            st.session_state.collection_running = False
                except (TypeError, ValueError):
                    st.error("조회 날짜와 시간을 변환할 수 없습니다.")

    collection_result = st.session_state.collection_result
    if collection_result and not st.session_state.show_collection_form:
        collection_items = collection_result.get("items") or []
        history_available = list_available
        history_items = list(items)
        if history_available:
            try:
                if any(not item.get("bid_no") or item.get("bid_order") is None for item in history_items):
                    raise ValueError("분석 이력의 공고번호 또는 차수가 누락되었습니다.")
            except (APIError, ValueError) as exc:
                history_available = False
                st.warning(f"분석 이력을 완전히 확인하지 못해 분석 시작을 비활성화했습니다. {exc}")
        existing_by_notice = {
            (str(item["bid_no"]), str(item["bid_order"])): item
            for item in history_items
            if item.get("bid_no") and item.get("bid_order") is not None
        }
        analysis_targets = []
        target_keys = set()
        for prepared in collection_items:
            notice = prepared.get("notice") or {}
            key = (str(notice.get("bid_no") or ""), str(notice.get("bid_order") or "000"))
            if (history_available and key[0] and key not in target_keys
                    and key not in existing_by_notice
                    and prepared.get("agent_required") is True
                    and (prepared.get("filter") or {}).get("decision") != "excluded"):
                analysis_targets.append(notice)
                target_keys.add(key)
        auto_excluded = [
            item for item in collection_items
            if (item.get("filter") or {}).get("decision") == "excluded"
            or (
                item.get("agent_required") is False
                and bool((item.get("filter") or {}).get("hard_exclusions"))
            )
        ]

        st.divider()
        st.subheader("공고 수집 결과")
        st.caption("현재 Streamlit 세션에만 임시로 보관된 결과입니다.")
        if st.session_state.collection_page_notice:
            st.warning(st.session_state.collection_page_notice)
        if st.button("수집 설정으로 돌아가기", key="analysis_collection_back"):
            st.session_state.show_collection_form = True
            st.rerun()
        with st.container(key="collection_summary"):
            result_all, result_target, result_excluded = st.columns(3)
            result_all.metric("현재 페이지 수집", len(collection_items))
            result_target.metric("현재 페이지 신규 분석 대상", len(analysis_targets))
            result_excluded.metric("현재 페이지 자동 제외", len(auto_excluded))

        if not collection_items:
            st.info("해당 기간에 수집된 공고가 없습니다.")

        table_rows = []
        displayed_keys = set()
        for prepared in collection_items:
            notice = prepared.get("notice") or {}
            filter_result = prepared.get("filter") or {}
            key = (str(notice.get("bid_no") or ""), str(notice.get("bid_order") or "000"))
            if key[0] and key in displayed_keys:
                continue
            if key[0]:
                displayed_keys.add(key)
            is_excluded = filter_result.get("decision") == "excluded" or (
                prepared.get("agent_required") is False
                and bool(filter_result.get("hard_exclusions"))
            )
            if is_excluded:
                filter_label = "자동 제외"
            elif key in existing_by_notice:
                filter_label = "분석 이력 있음"
            elif key in target_keys:
                filter_label = "분석 대상"
            elif not history_available:
                filter_label = "분석 이력 확인 불가"
            else:
                filter_label = "필터 결과 확인 필요"
            reasons = [hit.get("reason") for hit in filter_result.get("hard_exclusions") or []
                       if isinstance(hit, dict) and hit.get("reason")] if is_excluded else []
            table_rows.append({"공고명": shown(notice.get("title")), "필터 결과": filter_label,
                               "제외 사유": reasons})

        if table_rows:
            badge_tones = {"분석 대상": "target", "자동 제외": "excluded",
                           "분석 이력 있음": "history"}
            rows_html = []
            for row in table_rows:
                reasons_html = "".join(f"<div>{html.escape(str(reason))}</div>" for reason in row["제외 사유"])
                reason_block = f'<div class="collection-reason">{reasons_html}</div>' if reasons_html else ""
                tone = badge_tones.get(row["필터 결과"], "unknown")
                rows_html.append(
                    '<div class="collection-table-row" role="row">'
                    f'<div role="cell"><div class="collection-title">{html.escape(row["공고명"])}</div>'
                    f'{reason_block}</div>'
                    f'<div role="cell"><span class="collection-badge {tone}">'
                    f'{html.escape(row["필터 결과"])}</span></div></div>'
                )
            st.markdown(
                '<div class="collection-table" role="table" aria-label="공고 수집 결과">'
                '<div class="collection-table-head" role="row">'
                '<div role="columnheader">공고명</div><div role="columnheader">필터 결과</div></div>'
                + "".join(rows_html) + '</div>',
                unsafe_allow_html=True,
            )

        with st.container(key="collection_controls", border=True):
            with st.container(key="collection_action_row"):
                info_col, button_col = st.columns([4, 1], vertical_alignment="center", gap="small")
                with info_col:
                    st.markdown(
                        '<div class="collection-action-copy">'
                        f'<div class="collection-action-count">신규 분석 대상 {len(analysis_targets)}건</div>'
                        '<div class="collection-action-note">현재 페이지에서 분석 이력이 없는 공고만 분석합니다.</div>'
                        '</div>',
                        unsafe_allow_html=True,
                    )
                with button_col:
                    st.button(
                        f"분석 시작 ({len(analysis_targets)}건)",
                        key="collection_analyze_button",
                        type="primary",
                        disabled=(
                            not backend_healthy
                            or not history_available
                            or not analysis_targets
                            or st.session_state.collection_running
                            or st.session_state.analysis_start_running
                            or bool(st.session_state.analysis_start_results)
                        ),
                        on_click=queue_analysis_start,
                        args=(analysis_targets,),
                        use_container_width=True,
                    )
            st.markdown('<div class="collection-action-divider"></div>', unsafe_allow_html=True)

            if st.session_state.collection_query:
                current_page = st.session_state.collection_page
                total_pages = collection_total_pages(collection_result)
                last_page = total_pages if total_pages is not None else st.session_state.collection_last_page
                with st.container(key="collection_pagination"):
                    _, previous_col, page_col, next_col, _ = st.columns(
                        [3, 1.25, 1.4, 1.25, 3], vertical_alignment="center", gap="small"
                    )
                    previous_clicked = previous_col.button(
                        "이전 페이지", key="collection_previous_page",
                        disabled=st.session_state.collection_running or st.session_state.analysis_start_running or current_page == 1,
                        use_container_width=True,
                    )
                    page_col.markdown(
                        f'<div class="collection-page-label">현재 {current_page}페이지</div>',
                        unsafe_allow_html=True,
                    )
                    next_clicked = next_col.button(
                        "다음 페이지", key="collection_next_page",
                        disabled=st.session_state.collection_running or st.session_state.analysis_start_running or (last_page is not None and current_page >= last_page),
                        use_container_width=True,
                    )
                if previous_clicked or next_clicked:
                    st.session_state.collection_requested_page = current_page - 1 if previous_clicked else current_page + 1
                    st.session_state.collection_page_notice = None
                    st.session_state.collection_running = True
                    st.rerun()
                if st.session_state.collection_requested_page is not None:
                    requested_page = st.session_state.collection_requested_page
                    begin_dt, end_dt = st.session_state.collection_query
                    try:
                        with st.spinner(f"{requested_page}페이지 공고를 조회하고 규칙 필터를 적용하고 있습니다."):
                            page_result = run_collection_pipeline(
                                begin_dt=begin_dt, end_dt=end_dt,
                                page_no=requested_page, num_of_rows=20,
                            )
                        page_items = page_result.get("items") or []
                        if requested_page > current_page and not page_items:
                            st.session_state.collection_last_page = current_page
                            st.session_state.collection_page_notice = "마지막 페이지입니다."
                        else:
                            st.session_state.collection_result = page_result
                            st.session_state.collection_page = requested_page
                            st.session_state.analysis_start_results = []
                            page_total = collection_total_pages(page_result)
                            st.session_state.collection_last_page = (
                                page_total if page_total is not None
                                else (requested_page if len(page_items) < 20 else None)
                            )
                    except APIError as exc:
                        st.session_state.collection_page_notice = str(exc)
                    finally:
                        st.session_state.collection_requested_page = None
                        st.session_state.collection_running = False
                    st.rerun()

        analysis_start_results = st.session_state.analysis_start_results
        if analysis_start_results:
            confirmed_failures = [
                result for result in analysis_start_results
                if not result.get("success") and (
                    result.get("message") == "Backend가 분석 요청을 수락하지 않았습니다."
                    or (result.get("bid_order") is not None and result.get("error"))
                )
            ]
            uncertain_count = (
                len(analysis_start_results)
                - sum(result.get("success") is True for result in analysis_start_results)
                - len(confirmed_failures)
            )
            st.info("분석 요청 처리가 종료되었습니다. 실제 Agent 분석 상태는 공고 분석 목록에서 확인하세요.")
            if confirmed_failures:
                st.error(f"분석 요청 실패가 확인된 공고 {len(confirmed_failures)}건이 있습니다.")
            if uncertain_count:
                st.caption(f"{uncertain_count}건은 요청 접수 여부를 확인하지 못했습니다. 공고 분석 목록에서 상태를 확인하세요.")
            if st.button("공고 분석 목록으로 이동", key="collection_go_analysis_list"):
                go_analysis_list()
                st.rerun()

        if st.session_state.analysis_start_pending is not None:
            pending_notices = st.session_state.analysis_start_pending
            request_results = []
            request_count = len(pending_notices)
            st.write(f"현재 페이지의 신규 분석 대상 {request_count}건을 분석 요청하고 있습니다.")
            request_progress = st.progress(0, text=f"0 / {request_count} 분석 요청 전송")
            try:
                for request_index, notice in enumerate(pending_notices, start=1):
                    try:
                        response = start_analysis(notice.get("bid_no"), mode="OPERATION")
                        request_results.append({
                            "bid_no": notice.get("bid_no"), "title": notice.get("title"),
                            "success": response.get("accepted") is True,
                            "result_key": response.get("result_key"),
                            "workflow_status": response.get("workflow_status"),
                            "message": "분석 요청 접수" if response.get("accepted") is True
                                       else "Backend가 분석 요청을 수락하지 않았습니다.",
                            "error": None,
                        })
                    except APIError as exc:
                        saved = verify_analysis_start(notice.get("bid_no"), notice.get("bid_order") or "000") if exc.status_code is None else None
                        saved_status = analysis_start_state(saved) if saved else None
                        request_results.append({
                            "bid_no": notice.get("bid_no"), "title": notice.get("title"),
                            "success": saved_status is not None,
                            "result_key": saved.get("result_key") if saved else None,
                            "workflow_status": saved.get("workflow_status") if saved else None,
                            "message": f"저장 상태 확인됨 · {status_label(saved_status)}" if saved_status else "분석 시작 여부를 확인할 수 없습니다",
                            "error": analysis_start_error(exc) if exc.status_code is not None else None,
                            "unconfirmed": exc.status_code is None and saved_status is None,
                            "bid_order": notice.get("bid_order") or "000",
                        })
                    except Exception as exc:
                        request_results.append({
                            "bid_no": notice.get("bid_no"), "title": notice.get("title"),
                            "success": False, "result_key": None, "workflow_status": None,
                            "message": None, "error": str(exc) or type(exc).__name__,
                        })
                    request_progress.progress(request_index / request_count, text=f"{request_index} / {request_count} 분석 요청 전송")
            finally:
                st.session_state.analysis_start_results = request_results
                st.session_state.analysis_start_pending = None
                st.session_state.analysis_start_running = False
            st.rerun()

    st.divider()

    # 요약 카드
    with st.container(key="analysis_summary"):
        c1, c2, c3, c4 = st.columns(4)
        summary_statuses = [status_of(item) for item in items]

        c1.metric("전체 공고", len(items) if list_available else "-")
        c2.metric("분석 중", summary_statuses.count("RUNNING") if list_available else "-")
        c3.metric(
            "담당자 확인 대기",
            sum(status in {"WAITING_HUMAN", "FINAL_REVIEW_PENDING"} for status in summary_statuses)
            if list_available else "-",
        )
        c4.metric(
            "처리 완료",
            sum(status in {"EARLY_EXIT", *FINAL_WORKFLOW_STATUSES} for status in summary_statuses)
            if list_available else "-",
        )

    # 검색 / 필터
    search_col, _, filter_col = st.columns([3, 1.6, 1.4], gap="medium")

    with search_col:
        search = st.text_input(
            "검색",
            placeholder="공고명·기관·공고번호 검색",
            label_visibility="collapsed",
            key="analysis_search",
        )

    with filter_col:
        status_filter = st.selectbox(
            "상태",
            ["전체", "분석 중", "참가 자격 확인 대기", "최종 검토 대기", "분석 완료",
             "정밀 검토 진행 결정", "최종 결정 보류", "제외 결정", "조기 종료", "실패"],
            label_visibility="collapsed",
            key="analysis_status_filter",
        )

    filtered = [
        item for item in items
        if (not search or search.lower() in " ".join(
            str(item.get(key) or "") for key in ("bid_no", "name", "org")
        ).lower())
        and matches_status_filter(item, status_filter)
    ]
    filter_snapshot = (search, status_filter)
    if st.session_state.analysis_filter_snapshot != filter_snapshot:
        st.session_state.analysis_page = 1
        st.session_state.analysis_filter_snapshot = filter_snapshot
    page_count = max(1, math.ceil(len(filtered) / 10))
    st.session_state.analysis_page = min(st.session_state.analysis_page, page_count)
    current_page = st.session_state.analysis_page
    visible = filtered[(current_page - 1) * 10:current_page * 10]
    visible_keys = {(item.get("bid_no"), item.get("bid_order") or "000") for item in visible}
    hidden_running = [
        item for item in items
        if status_of(item) == "RUNNING"
        and (item.get("bid_no"), item.get("bid_order") or "000") not in visible_keys
    ]
    if hidden_running:
        monitor_hidden_running(hidden_running)
    if list_available and not filtered:
        st.info("표시할 공고가 없습니다.")
    if filtered:
        with st.container(key="analysis_notice_list"):
            columns = st.columns([4.5, 1.2, 1.2, 1.5, 2.2], gap="small")
            for column, heading in zip(
                columns, ("공고명 / 기관 / 공고번호", "마감일", "현재 단계", "상태", "AI 종합 의견")
            ):
                column.markdown(f'<span class="analysis-list-heading">{heading}</span>', unsafe_allow_html=True)

            for index, item in enumerate(visible):
                with st.container(key=f"analysis_notice_row_{index}"):
                    name_col, deadline_col, stage_col, status_col, opinion_col = st.columns(
                        [4.5, 1.2, 1.2, 1.5, 2.2], gap="small", vertical_alignment="center"
                    )
                    with name_col:
                        if st.button(
                            shown(item.get("name")),
                            key=f"analysis_notice_name_{index}_{item.get('result_key')}",
                            use_container_width=True,
                        ):
                            go_detail(item)
                            st.rerun()
                        st.markdown(
                            f'<div class="notice-meta">{html.escape(shown(item.get("org")))} · '
                            f'{html.escape(shown(item.get("bid_no")))}</div>',
                            unsafe_allow_html=True,
                        )
                    deadline_col.write(format_date(item.get("deadline_at")))
                    if status_of(item) == "RUNNING":
                        show_running_list_status(item, stage_col.empty(), status_col.empty())
                    else:
                        with stage_col:
                            st.markdown(stage_chip(item.get("stage")), unsafe_allow_html=True)
                        with status_col:
                            st.markdown(status_badge(status_of(item)), unsafe_allow_html=True)
                    opinion_col.markdown(ai_opinion_badge(item.get("ai_opinion"), item.get("status")), unsafe_allow_html=True)

    if list_available and page_count > 1:
        with st.container(key="analysis_pagination"):
            previous_col, page_col, next_col = st.columns(
                [40, 104, 40], vertical_alignment="center", gap="small"
            )
            previous_clicked = previous_col.button(
                "〈", key="analysis_previous_page", disabled=current_page == 1,
                use_container_width=True,
            )
            page_col.markdown(
                f'<div class="excluded-page-indicator">{current_page} / {page_count} 페이지</div>',
                unsafe_allow_html=True,
            )
            next_clicked = next_col.button(
                "〉", key="analysis_next_page", disabled=current_page >= page_count,
                use_container_width=True,
            )
        if previous_clicked or next_clicked:
            st.session_state.analysis_page = current_page - 1 if previous_clicked else current_page + 1
            st.rerun()


# =========================================================
# UI02. 제외 공고 목록
# =========================================================
elif st.session_state.page == "excluded_list":
    title_col, _ = st.columns([5, 1], vertical_alignment="bottom")
    with title_col:
        st.header("제외 공고 목록")
        st.caption("현재 제외 상태인 분석 공고입니다. 규칙 필터 자동 제외 공고는 포함하지 않습니다.")
    st.divider()

    excluded_items = []
    uncertain_count = 0
    list_available = backend_healthy
    if backend_healthy:
        try:
            excluded_items, uncertain_count = load_excluded_notices()
        except (APIError, ValueError) as exc:
            st.error(f"제외 공고 목록을 완전히 조회하지 못했습니다. {exc}")
            list_available = False
    if uncertain_count:
        st.warning(f"현재 제외 유형 또는 상세 상태를 확인할 수 없는 후보 {uncertain_count}건은 목록에서 제외했습니다.")

    with st.container(key="excluded_summary"):
        total_col, eligibility_col, human_col = st.columns(3)
        total_col.metric("전체 제외", len(excluded_items) if list_available else "-")
        eligibility_col.metric(
            "자격 미충족",
            sum(item["excluded_type"] == "자격 미충족" for item in excluded_items) if list_available else "-",
        )
        human_col.metric(
            "담당자 제외",
            sum(item["excluded_type"] in {"HITL ①", "HITL ②"} for item in excluded_items)
            if list_available else "-",
        )

    saved_filter = st.session_state.excluded_filter_snapshot
    if saved_filter is not None:
        if "excluded_search" not in st.session_state:
            st.session_state.excluded_search = saved_filter[0]
        if "excluded_type_filter" not in st.session_state:
            st.session_state.excluded_type_filter = saved_filter[1]

    search_col, _, filter_col = st.columns([3, 1.6, 1.4], gap="medium", vertical_alignment="center")
    with search_col:
        search = st.text_input(
            "제외 공고 검색", placeholder="공고명·공고번호 검색",
            label_visibility="collapsed", key="excluded_search",
        )
    with filter_col:
        excluded_filter = st.selectbox(
            "제외 유형", ["전체", "자격 미충족", "HITL ①", "HITL ②"],
            label_visibility="collapsed", key="excluded_type_filter",
        )
    filter_snapshot = (search, excluded_filter)
    if st.session_state.excluded_filter_snapshot != filter_snapshot:
        st.session_state.excluded_page = 1
        st.session_state.excluded_filter_snapshot = filter_snapshot

    filtered = [
        item for item in excluded_items
        if (not search or search.lower() in f"{item.get('name') or ''} {item.get('bid_no') or ''}".lower())
        and (excluded_filter == "전체" or item["excluded_type"] == excluded_filter)
    ]
    page_count = max(1, math.ceil(len(filtered) / 10))
    st.session_state.excluded_page = min(st.session_state.excluded_page, page_count)
    current_page = st.session_state.excluded_page
    visible = filtered[(current_page - 1) * 10:current_page * 10]
    if list_available and not visible:
        st.info("표시할 제외 공고가 없습니다.")
    if visible:
        with st.container(key="excluded_notice_list"):
            headings = st.columns([4, 2, 1.5, 1.8], gap="small")
            for column, heading in zip(
                headings, ("공고명 / 공고번호·차수", "발주기관", "제외 유형", "최근 갱신 시각")
            ):
                column.markdown(f'<span class="analysis-list-heading">{heading}</span>', unsafe_allow_html=True)
            for index, item in enumerate(visible):
                with st.container(key=f"excluded_notice_row_{index}"):
                    name_col, org_col, type_col, updated_col = st.columns(
                        [4, 2, 1.5, 1.8], gap="small", vertical_alignment="center"
                    )
                    with name_col:
                        if st.button(
                            shown(item.get("name")),
                            key=f"excluded_notice_name_{index}_{item.get('result_key')}",
                            use_container_width=True,
                        ):
                            go_detail(item, return_page="excluded_list")
                            st.rerun()
                        st.markdown(
                            f'<div class="notice-meta">{html.escape(shown(item.get("bid_no")))} · '
                            f'{html.escape(shown(item.get("bid_order")))}</div>',
                            unsafe_allow_html=True,
                        )
                    org_col.markdown(
                        f'<div class="excluded-list-text">{html.escape(shown(item.get("org")))}</div>',
                        unsafe_allow_html=True,
                    )
                    badge_tone = {
                        "자격 미충족": "eligibility", "HITL ①": "hitl-one", "HITL ②": "hitl-two",
                    }[item["excluded_type"]]
                    type_col.markdown(
                        f'<span class="ui-chip excluded-type-{badge_tone}">'
                        f'{html.escape(item["excluded_type"])}</span>',
                        unsafe_allow_html=True,
                    )
                    updated_col.markdown(
                        f'<div class="excluded-list-text">{html.escape(format_excluded_updated_at(item.get("updated_at")))}</div>',
                        unsafe_allow_html=True,
                    )

    if list_available and page_count > 1:
        with st.container(key="excluded_pagination"):
            previous_col, page_col, next_col = st.columns(
                [40, 104, 40], vertical_alignment="center", gap="small"
            )
            previous_clicked = previous_col.button(
                "〈", key="excluded_previous_page", disabled=current_page == 1,
                use_container_width=True,
            )
            page_col.markdown(
                f'<div class="excluded-page-indicator">{current_page} / {page_count} 페이지</div>',
                unsafe_allow_html=True,
            )
            next_clicked = next_col.button(
                "〉", key="excluded_next_page", disabled=current_page >= page_count,
                use_container_width=True,
            )
        if previous_clicked or next_clicked:
            st.session_state.excluded_page = current_page - 1 if previous_clicked else current_page + 1
            st.rerun()

# =========================================================
# UI03. 공고 상세 보고서
# =========================================================
elif st.session_state.page == "detail":

    back_col, _, refresh_col = st.columns([1.4, 6, 1.2], vertical_alignment="center")
    with back_col:
        if st.button("← 목록으로", use_container_width=True):
            if st.session_state.detail_return_page == "excluded_list":
                go_excluded_list()
            else:
                go_analysis_list()
            st.rerun()
    with refresh_col:
        if st.button("새로고침", use_container_width=True):
            st.rerun()

    st.header("공고 상세 분석")
    if not st.session_state.selected_bid:
        st.info("공고 목록에서 공고를 선택해주세요.")
        st.stop()

    try:
        with st.spinner("분석 결과를 조회하고 있습니다..."):
            detail = get_analysis(
                st.session_state.selected_bid,
                st.session_state.selected_bid_order,
            )
    except APIError as exc:
        st.error(str(exc))
        st.stop()

    result = detail.get("result") or {}
    notice = result.get("notice") or st.session_state.selected_notice or {}
    progress = detail.get("progress") or {}
    status = analysis_start_state(detail)
    display_status = status_of({
        "status": status,
        "workflow_status": detail.get("workflow_status"),
        "final_decision": detail.get("final_decision"),
    })
    stage = progress.get("stage") or result.get("stage")
    st.subheader(shown(notice.get("name")))
    st.caption(f"{shown(notice.get('org'))} · {st.session_state.selected_bid}")
    notice_source_url = valid_http_url(notice.get("source_url"))
    if notice_source_url:
        st.markdown(f"[나라장터 공고 원문 열기]({notice_source_url})")

    # 기본 정보
    c1, c2, c3, c4 = st.columns(4)

    amount = notice.get("amount")
    c1.markdown(
        '<div class="summary-tile"><div class="summary-label">추정가격</div>'
        f'<div class="summary-value">{html.escape(format_amount_compact(amount))}</div>'
        f'<div class="summary-note">{html.escape(format_amount(amount))}</div></div>',
        unsafe_allow_html=True,
    )
    c2.markdown(
        '<div class="summary-tile"><div class="summary-label">입찰 마감</div>'
        f'<div class="summary-value">{html.escape(format_date(notice.get("deadline_at")))}</div></div>',
        unsafe_allow_html=True,
    )
    c3.markdown(
        '<div class="summary-tile"><div class="summary-label">현재 단계</div>'
        f'<div class="summary-value">{stage_chip(stage)}</div></div>',
        unsafe_allow_html=True,
    )
    c4.markdown(
        '<div class="summary-tile"><div class="summary-label">현재 상태</div>'
        f'<div class="summary-value">{status_badge(display_status)}</div></div>',
        unsafe_allow_html=True,
    )

    st.markdown('<div class="summary-row-gap" aria-hidden="true"></div>', unsafe_allow_html=True)

    final_decision = detail.get("final_decision") or {}
    if final_decision.get("decision") in FINAL_DECISION_STATUSES:
        decision = final_decision["decision"]
        st.markdown(
            '<section class="detail-summary-card">'
            '<h3>담당자 최종 결정</h3>'
            '<div class="detail-summary-main">'
            '<div><div class="detail-summary-label">최종 결정</div>'
            '<div class="detail-summary-primary">'
            + badge(
                final_decision_display(decision),
                "WAITING_HUMAN" if decision == "hold" else FINAL_DECISION_STATUSES[decision],
            )
            + '</div></div></div>'
            '<div class="detail-summary-secondary"><span class="detail-summary-label">결정 사유</span>'
            f'<span class="detail-summary-text">{html.escape(shown(final_decision.get("reason")))}</span></div>'
            '</section>',
            unsafe_allow_html=True,
        )

    if result and status == "RUNNING":
        with st.container(border=True):
            st.subheader("분석 진행 상태")
            show_running_detail_status(
                st.session_state.selected_bid,
                st.session_state.selected_bid_order,
                detail,
            )

    if not result:
        with st.container(border=True):
            st.subheader("분석 진행 상태" if status != "FAILED" else "분석 실패")
            st.markdown(status_badge(status), unsafe_allow_html=True)
            if status == "RUNNING":
                show_running_detail_status(
                    st.session_state.selected_bid,
                    st.session_state.selected_bid_order,
                    detail,
                )
            else:
                st.write("분석 결과 없음")
                workflow = detail.get("workflow_status")
                st.write(f"Workflow 상태: {WORKFLOW_LABELS.get(workflow, shown(workflow))}")
                if progress:
                    st.write(f"진행 단계: {stage_label(progress.get('stage'))}")
                    st.write(f"진행 내용: {shown(progress.get('message'))}")
            if detail.get("error"):
                st.error(shown(detail["error"]))
        st.stop()

    analysis_error = result.get("error") or detail.get("error")
    if analysis_error:
        if isinstance(analysis_error, dict):
            error_stage = analysis_error.get("stage")
            st.error(f"분석 실패 · 단계: {stage_label(error_stage)} · "
                     f"오류: {shown(analysis_error.get('message'))}")
        else:
            st.error(f"분석 실패 · {analysis_error}")

    eligibility = result.get("eligibility") or {}
    fitness = result.get("fitness") or {}
    fit_summary = result.get("fit_summary") or {}
    human_review = detail.get("human_review") or {}
    eligibility_overall = eligibility.get("overall")
    confirmation_needed = {
        "NEEDS_CHECK": "있음",
        "ELIGIBLE": "없음",
        "INELIGIBLE": "없음",
    }.get(eligibility_overall, "정보 없음" if isinstance(result.get("eligibility"), dict) else "-")
    waiting_for_eligibility = (
        result.get("status") == "WAITING_HUMAN" and stage == "ELIGIBILITY"
        and result.get("rfp_summary") is None
        and result.get("fitness") is None
        and result.get("fit_summary") is None
    )
    needs_check = [
        condition for condition in eligibility.get("conditions") or []
        if condition.get("verdict") == "NEEDS_CHECK"
    ]
    waiting_reasons = [
        f"{shown(condition.get('item_label'))}: "
        f"{display_text(condition.get('doc_text') or eligibility.get('waiting_reason'))}"
        for condition in needs_check
    ]
    waiting_reason_text = "\n".join(waiting_reasons) if waiting_reasons else display_text(eligibility.get("waiting_reason"))
    st.markdown(
        '<style>'
        '.detail-summary-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));'
        'align-items:stretch;gap:16px;margin-bottom:12px}'
        '.detail-summary-card{background:#fff;border:1px solid #E0E6F0;border-radius:10px;'
        'padding:14px 18px;min-width:0}'
        '.detail-summary-card h3{font-size:17px;line-height:1.4;margin:0 0 8px;color:#253047}'
        '.detail-summary-main{display:flex;align-items:end;justify-content:space-between;'
        'gap:12px;flex-wrap:wrap;margin-bottom:8px}'
        '.detail-summary-primary{font-size:21px;font-weight:700;line-height:1.3;color:#253047;'
        'overflow-wrap:anywhere}'
        '.detail-summary-label{font-size:12px;color:#8490A5;line-height:1.35}'
        '.detail-summary-text{font-size:13px;line-height:1.4;color:#253047;white-space:pre-wrap;'
        'overflow-wrap:anywhere}'
        '.detail-summary-inline{display:flex;align-items:baseline;gap:6px;flex-wrap:wrap}'
        '.detail-summary-secondary{display:flex;gap:8px;align-items:baseline;margin-top:5px}'
        '.detail-summary-secondary .detail-summary-label{flex:0 0 105px}'
        '.detail-summary-secondary .detail-summary-text{flex:1;min-width:0}'
        '.detail-summary-score{font-size:19px;font-weight:700;color:#253047}'
        '@media(max-width:700px){.detail-summary-grid{grid-template-columns:1fr}}'
        '.st-key-detail_qualification_table [class*="st-key-detail_qualification_row_"]{'
        'border-top:1px solid #E0E6F0;padding:12px 0}'
        '</style>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="detail-summary-grid">'
        '<section class="detail-summary-card">'
        '<h3>참가 자격</h3>'
        '<div class="detail-summary-main">'
        '<div><div class="detail-summary-label">종합 자격 판정</div>'
        f'<div class="detail-summary-primary">{html.escape(display(eligibility.get("overall")))}</div></div>'
        '<div class="detail-summary-inline"><span class="detail-summary-label">확인 필요 여부</span>'
        f'<span class="detail-summary-text">{html.escape(confirmation_needed)}</span></div>'
        '</div>'
        '<div class="detail-summary-secondary"><span class="detail-summary-label">확인 필요 사유</span>'
        f'<span class="detail-summary-text">{html.escape(waiting_reason_text)}</span></div>'
        '<div class="detail-summary-secondary"><span class="detail-summary-label">담당자 자격 확인</span>'
        f'<span class="detail-summary-text">{html.escape(human_decision_display(human_review.get("decision")))}</span></div>'
        '</section>'
        '<section class="detail-summary-card">'
        '<h3>참여 적합도</h3>'
        '<div class="detail-summary-main">'
        '<div><div class="detail-summary-label">종합 적합도</div>'
        f'<div class="detail-summary-primary">{html.escape(display(fitness.get("opinion")))}</div></div>'
        '<div class="detail-summary-inline"><span class="detail-summary-label">점수</span>'
        f'<span class="detail-summary-score">{html.escape(shown(fit_summary.get("score")))}</span></div>'
        '</div>'
        '<div class="detail-summary-label">의견 요약</div>'
        f'<div class="detail-summary-text">{html.escape(shown(fitness.get("opinion_summary")))}</div>'
        '</section></div>',
        unsafe_allow_html=True,
    )

    tab_qual, tab_similar, tab_fit, tab_ai = st.tabs(
        ["자격·요구사항", "유사 공고", "적합도", "AI 종합 의견"]
    )
    with tab_qual:
        # 자격 검토
        with st.container(border=True):
            st.subheader("자격 검토")
            eligibility = result.get("eligibility") or {}
            conditions = eligibility.get("conditions") or []
            if conditions:
                with st.container(key="detail_qualification_table"):
                    col1, col2, col3, col4 = st.columns([3.8, 1.7, 2.4, 2.1], gap="small")
                    col1.caption("자격 조건")
                    col2.caption("판정")
                    col3.caption("대조 결과")
                    col4.caption("근거")
                    for index, condition in enumerate(conditions):
                        with st.container(key=f"detail_qualification_row_{index}"):
                            name_col, verdict_col, match_col, evidence_col = st.columns(
                                [3.8, 1.7, 2.4, 2.1], gap="small", vertical_alignment="center"
                            )
                            name_col.write(shown(condition.get("item_label")))
                            verdict_tone = {
                                "ELIGIBLE": "DONE", "INELIGIBLE": "FAILED",
                                "NEEDS_CHECK": "WAITING_HUMAN",
                            }.get(condition.get("verdict"))
                            verdict_col.markdown(
                                badge(display(condition.get("verdict")), verdict_tone),
                                unsafe_allow_html=True,
                            )
                            match_col.write(display(condition.get("match")))
                            evidence_key = (
                                f"qual_evidence_{st.session_state.selected_bid}_"
                                f"{st.session_state.selected_bid_order}_{index}"
                            )
                            with evidence_col:
                                if st.button(
                                    "근거 닫기" if st.session_state.get(evidence_key) else "근거 보기",
                                    key=f"{evidence_key}_button",
                                ):
                                    st.session_state[evidence_key] = not st.session_state.get(evidence_key, False)
                            if st.session_state.get(evidence_key):
                                st.divider()
                                st.write(f"화면값: {shown(condition.get('screen_text'))}")
                                st.write(f"공고문 값: {display_text(condition.get('doc_text'))}")
                                st.write(f"대조 결과: {display(condition.get('match'))}")
                                evidence = condition.get("evidence") or {}
                                st.write(f"출처: {display(evidence.get('source'))}")
                                st.write(f"파일 ID: {shown(evidence.get('file_id'))}")
                                st.write(f"근거 위치: {evidence_location(evidence)}")
                                st.write(f"원문: {shown(evidence.get('quote'))}")
                                if evidence.get("verified") is False:
                                    st.warning("원문 검증 실패")
            else:
                st.caption("조건별 분석 결과 없음")
            if eligibility.get("early_exit_reason"):
                st.warning(f"조기 종료 사유: {eligibility['early_exit_reason']}")
            human_review = detail.get("human_review") or {}
            if human_review:
                st.write(f"담당자 자격 확인: {human_decision_display(human_review.get('decision'))}")
                st.write(f"확인 사유: {shown(human_review.get('reason'))}")

        # 사업 요구사항
        with st.container(border=True):
            st.subheader("사업 요구사항")
            rfp = result.get("rfp_summary") or {}
            if waiting_for_eligibility:
                st.info("참가 자격 확인 대기 중 · 사업 요구사항 분석 미실행")
            else:
                requirement_fields = (
                    ("scope", "사업 범위"), ("period", "사업 기간"),
                    ("staffing", "요구 인력"), ("track_record", "요구 실적"),
                    ("evaluation", "평가 기준"), ("cautions", "주의 조항"),
                )
                for pair_start in range(0, len(requirement_fields), 2):
                    left, right = st.columns(2, gap="medium")
                    for column, (key, label) in zip((left, right), requirement_fields[pair_start:pair_start + 2]):
                        with column:
                            show_text_item(label, rfp.get(key))
                budget = rfp.get("budget") or {}
                amount = budget.get("amount")
                budget_text = format_amount(amount)
                if isinstance(budget.get("vat_included"), bool):
                    vat_text = "부가세 포함" if budget["vat_included"] else "부가세 별도"
                    budget_text = f"{budget_text}  \n{vat_text}"
                amount_col, domain_col = st.columns(2, gap="medium")
                with amount_col:
                    st.markdown(f"**추정가격**  \n{budget_text}")
                    show_evidence(budget.get("evidence"))
                with domain_col:
                    st.markdown(f"**사업 분야**  \n{', '.join(display(domain) for domain in rfp.get('domains') or []) or '분야 정보 없음'}")
            attachments = result.get("attachments") or []
            for attachment in attachments:
                show_attachment(attachment)

    with tab_similar:
        st.markdown(
            '<style>'
            '.similar-summary-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:16px 0 22px}'
            '.similar-summary-card,.similar-case-card{background:#fff;border:1px solid #E0E6F0;'
            'border-radius:10px;padding:16px 18px;min-width:0}'
            '.similar-summary-label,.similar-case-no{font-size:12px;color:#8490A5}'
            '.similar-summary-value{font-size:21px;font-weight:700;color:#253047;line-height:1.4;margin:6px 0}'
            '.similar-summary-note,.similar-case-text{font-size:14px;color:#253047;line-height:1.55;'
            'white-space:pre-wrap;overflow-wrap:anywhere}'
            '.similar-case-card{margin:8px 0;padding:12px 16px}'
            '.similar-case-header{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}'
            '.similar-case-header-main{min-width:0}'
            '.similar-case-name{font-size:16px;font-weight:650;color:#253047;line-height:1.45;overflow-wrap:anywhere}'
            '.similar-case-no{margin:2px 0 0}'
            '.similar-case-result{flex:none}'
            '.similar-case-divider{border:0;border-top:1px solid #E0E6F0;margin:10px 0 8px}'
            '.similar-case-caption{font-size:12px;color:#8490A5;margin-bottom:3px}'
            '.similar-reference-note{display:flex;align-items:flex-start;gap:8px;padding:9px 12px;'
            'background:#eef3ff;border-radius:8px;color:#253047;font-size:13px;line-height:1.45;margin:8px 0 12px}'
            '.similar-reference-icon{flex:none;color:#3568E8;font-size:14px;font-weight:700}'
            '.similar-reference-note strong{display:block;margin-bottom:2px}'
            '@media(max-width:800px){.similar-summary-grid{grid-template-columns:1fr}}'
            '</style>',
            unsafe_allow_html=True,
        )
        st.subheader("유사 공고 분석")
        st.caption("확보된 과거 개찰결과를 바탕으로 이력과 경쟁 환경, 참고 사례를 확인합니다.")
        if waiting_for_eligibility:
            st.info("참가 자격 확인 후 유사 공고 분석이 진행됩니다.")
        fitness = result.get("fitness") or {}
        history = fitness.get("history") or {}
        competition = fitness.get("competition") or {}
        similar_cases = fitness.get("similar_cases") or []
        fit_summary = result.get("fit_summary") or {}
        similar_error = bool(analysis_error) or result.get("status") == "FAILED"
        analysis_complete = result.get("status") == "DONE"
        analysis_ready = bool(fitness) and analysis_complete

        if analysis_ready and not similar_error:
            same_org = history.get("same_org") or {}
            incumbent = competition.get("incumbent") or {}
            history_count = history.get("sample_size")
            history_count_text = f"{history_count}건" if history_count is not None else "정보 없음"
            history_note = (
                "매칭 조건 충족 공고 없음" if history_count == 0
                else history.get("basis") or ""
            )
            bid_count = same_org.get("bid_count")
            win_count = same_org.get("win_count")
            notice_count = same_org.get("notice_count")
            has_lg_history = any(value is not None for value in (bid_count, win_count, notice_count))
            lg_value = (
                f"{bid_count}건 응찰" if bid_count is not None
                else f"{win_count}건 낙찰" if win_count is not None
                else f"{notice_count}건 공고" if notice_count is not None
                else "확인 불가"
            )
            lg_note = (
                " · ".join(
                    part for part in (
                        f"낙찰 {win_count}건" if win_count is not None and bid_count is not None else "",
                        f"공고 {notice_count}건" if notice_count is not None and (bid_count is not None or win_count is not None) else "",
                    ) if part
                ) if has_lg_history else "분석 가능한 이력 없음"
            )
            avg_bidders = competition.get("avg_bidders")
            competition_count = competition.get("sample_size")
            competition_value = (
                "표본 부족" if competition_count == 0
                else f"평균 응찰 {avg_bidders}곳" if avg_bidders is not None
                else f"직전 낙찰자 {incumbent['name']}" if incumbent.get("name")
                else f"표본 {competition_count}건" if competition_count is not None
                else "확인 불가"
            )
            competition_note = (
                "경쟁 환경 판단 불가" if competition_count == 0
                else " · ".join(
                    part for part in (
                        f"표본 {competition_count}건" if competition_count is not None else "",
                        f"직전 낙찰자 {incumbent['name']}" if incumbent.get("name") and avg_bidders is not None else "",
                    ) if part
                )
            )
            st.markdown(
                '<div class="similar-summary-grid">'
                '<div class="similar-summary-card"><div class="similar-summary-label">매칭 이력 표본</div>'
                f'<div class="similar-summary-value">{html.escape(history_count_text)}</div>'
                f'<div class="similar-summary-note">{html.escape(history_note)}</div></div>'
                '<div class="similar-summary-card"><div class="similar-summary-label">LG 과거 응찰 이력</div>'
                f'<div class="similar-summary-value">{html.escape(lg_value)}</div>'
                f'<div class="similar-summary-note">{html.escape(lg_note)}</div></div>'
                '<div class="similar-summary-card"><div class="similar-summary-label">경쟁 환경</div>'
                f'<div class="similar-summary-value">{html.escape(competition_value)}</div>'
                f'<div class="similar-summary-note">{html.escape(competition_note)}</div></div>'
                '</div>',
                unsafe_allow_html=True,
            )
            with st.expander("과거 이력·경쟁 환경 세부 정보"):
                for fact in fit_summary.get("history") or []:
                    st.write(f"{shown(fact.get('label'))}: {shown(fact.get('fact'))}")
                    if fact.get("reference"):
                        st.caption(f"비교값·출처: {fact['reference']}")
                for fact in fit_summary.get("competition") or []:
                    st.write(f"{shown(fact.get('label'))}: {shown(fact.get('fact'))}")
                    if fact.get("reference"):
                        st.caption(f"비교값·출처: {fact['reference']}")
                similar_projects = history.get("similar_projects") or {}
                if similar_projects:
                    st.write(f"유사 사업 이력: 공고 {info_value(similar_projects.get('notice_count'))}건 · "
                             f"응찰 {info_value(similar_projects.get('bid_count'))}건 · "
                             f"낙찰 {info_value(similar_projects.get('win_count'))}건")
                else:
                    st.write("유사 사업 이력: 정보 없음")
                if similar_projects.get("label"):
                    st.caption(f"유사 사업 분류: {similar_projects['label']}")
                st.write(f"직전 사업 공고번호: {info_value(incumbent.get('prev_bid_no'))}")
                st.write(f"직전 낙찰자 LG CNS 여부: {'예' if incumbent.get('is_us') is True else '아니오' if incumbent.get('is_us') is False else '정보 없음'}")
                top_competitors = competition.get("top_competitors") or []
                st.write("주요 경쟁 업체: " + (", ".join(str(name) for name in top_competitors) if top_competitors else "정보 없음"))
                st.write(f"경쟁 환경 집계 근거: {info_value(competition.get('basis'))}")
                queried_at = (result.get("meta") or {}).get("bid_result_queried_at")
                if queried_at:
                    st.caption(f"개찰결과 조회 시각: {format_date(queried_at)}")

        st.markdown("#### 유사 공고 목록")
        if similar_error:
            st.error("유사 공고 분석 결과를 확인할 수 없습니다.")
        elif analysis_complete and not fitness:
            st.info("유사 공고 분석 데이터가 제공되지 않았습니다.")
        elif waiting_for_eligibility:
            pass
        elif not analysis_ready:
            st.info("유사 공고 분석 대기 · 적합도 분석이 완료되면 결과를 확인할 수 있습니다.")
        elif not similar_cases:
            if history.get("sample_size") == 0:
                st.info("매칭된 유사 공고가 없습니다. 현재 확보된 데이터 범위에서 매칭 이력 표본이 0건입니다.")
            elif history.get("sample_size"):
                st.info("표시할 참고 유사 사례가 없습니다. 매칭 이력의 개별 공고 목록은 현재 응답에 제공되지 않습니다.")
            else:
                st.info("표시할 유사 공고 사례가 없습니다. 매칭 이력 데이터도 확인되지 않습니다.")
        else:
            if history.get("sample_size") == 0:
                st.markdown(
                    '<div class="similar-reference-note">'
                    '<span class="similar-reference-icon" aria-hidden="true">ⓘ</span>'
                    '<div><strong>참고 유사 사례</strong>'
                    '매칭 이력 표본이 0건이므로 아래 사례가 매칭 Agent의 선정 결과와 일치하는지는 확인되지 않았습니다.'
                    '</div></div>',
                    unsafe_allow_html=True,
                )
            for case in similar_cases:
                st.markdown(
                    '<div class="similar-case-card">'
                    '<div class="similar-case-header"><div class="similar-case-header-main">'
                    f'<div class="similar-case-name">{html.escape(shown(case.get("name")))}</div>'
                    f'<div class="similar-case-no">공고번호 {html.escape(shown(case.get("bid_no")))}</div></div>'
                    f'<div class="similar-case-result">{badge(shown(case.get("result")))}</div>'
                    '</div><hr class="similar-case-divider">'
                    '<div class="similar-case-caption">유사 판단 이유</div>'
                    f'<div class="similar-case-text">{html.escape(shown(case.get("why_similar")))}</div>'
                    + (
                        '<div class="similar-case-caption" style="margin-top:10px">미응찰 사유</div>'
                        f'<div class="similar-case-text">{html.escape(shown(case.get("why_not_followed")))}</div>'
                        if case.get("why_not_followed") else ''
                    )
                    + '</div>',
                    unsafe_allow_html=True,
                )

        st.markdown("#### 데이터 상태 및 분석 한계")
        if analysis_ready and not similar_error and similar_cases and history.get("sample_size") != 0:
            st.caption("표시된 사례와 매칭 이력 표본은 생성 경로가 달라, 현재 데이터만으로 일치 여부를 검증할 수 없습니다.")
        st.caption("유사 공고 분석은 현재 확보된 과거 개찰결과를 기준으로 수행됩니다. 매칭 결과가 없더라도 실제 유사 사업이 존재하지 않는다는 의미는 아닙니다.")

    with tab_fit:
        # 적합도 검토
        st.markdown(
            '<style>'
            '.st-key-detail_fitness_table [class*="st-key-detail_fitness_row_"]{'
            'border-top:1px solid #E0E6F0;padding:10px 0}'
            '.st-key-detail_fitness_comparison [class*="st-key-detail_fitness_comparison_row_"]{'
            'border-top:1px solid #E0E6F0;padding:10px 0}'
            '</style>',
            unsafe_allow_html=True,
        )
        with st.container(border=True):
            st.subheader("적합도 검토")
            if waiting_for_eligibility:
                st.info("참가 자격 확인 후 적합도 분석이 진행됩니다.")
            fitness = result.get("fitness") or {}
            fit_summary = result.get("fit_summary") or {}
            criteria = fitness.get("criteria") or []
            summary_criteria = {
                str(item.get("key")): item
                for item in fit_summary.get("criteria") or []
                if item.get("key") is not None
            }
            matched_summary_keys = set()
            if criteria:
                with st.container(key="detail_fitness_table"):
                    name_col, result_col, basis_col, evidence_col = st.columns(
                        [3.8, 1.7, 3.4, 2.1], gap="small"
                    )
                    name_col.caption("평가 기준")
                    result_col.caption("판정")
                    basis_col.caption("판정 이유")
                    evidence_col.caption("근거")
                    for index, criterion in enumerate(criteria):
                        criterion_id = str(criterion.get("criterion_id"))
                        summary_item = summary_criteria.get(criterion_id) or {}
                        if summary_item:
                            matched_summary_keys.add(criterion_id)
                        with st.container(key=f"detail_fitness_row_{index}"):
                            name_col, result_col, basis_col, evidence_col = st.columns(
                                [3.8, 1.7, 3.4, 2.1], gap="small", vertical_alignment="center"
                            )
                            name_col.write(shown(criterion.get("criterion")))
                            verdict = summary_item.get("result") or criterion.get("result")
                            verdict_tone = {
                                "MET": "DONE", "NOT_MET": "FAILED",
                                "NEEDS_CHECK": "WAITING_HUMAN",
                            }.get(verdict)
                            result_col.markdown(
                                badge(display(verdict), verdict_tone), unsafe_allow_html=True
                            )
                            basis_col.write(shown(summary_item.get("fact") or criterion.get("basis")))
                            evidence_key = (
                                f"fit_evidence_{st.session_state.selected_bid}_"
                                f"{st.session_state.selected_bid_order}_{index}"
                            )
                            evidence = criterion.get("evidence") or summary_item.get("evidence")
                            rule_basis = criterion.get("basis") or ""
                            is_code_judgement = "(코드 판정)" in rule_basis
                            with evidence_col:
                                if evidence or is_code_judgement:
                                    if st.button(
                                        "근거 닫기" if st.session_state.get(evidence_key) else "근거 보기",
                                        key=f"{evidence_key}_button",
                                    ):
                                        st.session_state[evidence_key] = not st.session_state.get(evidence_key, False)
                                else:
                                    st.text("-")
                            if (evidence or is_code_judgement) and st.session_state.get(evidence_key):
                                st.divider()
                                if is_code_judgement:
                                    st.write(f"판정 이유: {rule_basis}")
                                    if "공고명" in rule_basis:
                                        st.write(f"공고명: {shown(notice.get('name'))}")
                                    if "공고 사업금액" in rule_basis:
                                        st.write(f"추정가격: {format_amount(notice.get('amount'))}")
                                    elif "제안요청서 사업금액" in rule_basis:
                                        budget = (result.get("rfp_summary") or {}).get("budget") or {}
                                        st.write(f"제안요청서 사업금액: {format_amount(budget.get('amount'))}")
                                    if notice_source_url:
                                        st.markdown(f"[나라장터 공고 원문 열기]({notice_source_url})")
                                elif isinstance(evidence, dict):
                                    st.write(f"근거 위치: {evidence_location(evidence)}")
                                    st.write(f"출처: {display(evidence.get('source'))}")
                                    for field, label in (("file_id", "파일 ID"), ("quote", "원문 인용")):
                                        value = evidence.get(field)
                                        st.write(f"{label}: {shown(value) if value is not None and value != '' else '미제공'}")
                                    missing_citation = any(
                                        evidence.get(field) is None or evidence.get(field) == ""
                                        for field in ("file_id", "page", "quote")
                                    )
                                    if missing_citation:
                                        st.write("원문 검증 상태: 원문 대조 불가")
                                        st.info("원문 인용 정보 없음 · 원문 대조 불가")
                                    elif evidence.get("verified") is False:
                                        st.write("원문 검증 상태: 실패")
                                        st.warning("원문 검증 실패")
                                    elif evidence.get("verified") is True:
                                        st.write("원문 검증 상태: 완료")
                                        st.success("원문 검증 완료")
                                    else:
                                        st.write("원문 검증 상태: 미확인")
                                        st.info("검증 상태 미확인")
            elif not waiting_for_eligibility:
                st.caption("기준별 분석 결과 없음")
            unmatched_summary = [
                item for key, item in summary_criteria.items()
                if key not in matched_summary_keys
            ]
            if summary_criteria or any(c.get("few_samples") for c in criteria):
                with st.expander("기준표 비교 정보"):
                    with st.container(key="detail_fitness_comparison"):
                        name_col, bid_col, no_bid_col, note_col = st.columns(
                            [3.2, 2.3, 2.3, 2.2], gap="small"
                        )
                        name_col.caption("평가 기준")
                        bid_col.caption("LG 응찰 사업")
                        no_bid_col.caption("LG 미응찰 사업")
                        note_col.caption("비고")
                        for index, criterion in enumerate(criteria):
                            criterion_id = str(criterion.get("criterion_id"))
                            summary_item = summary_criteria.get(criterion_id) or {}
                            reference = summary_item.get("reference")
                            bid_value = no_bid_value = None
                            notes = []
                            if isinstance(reference, str):
                                prefix, separator, statistics = reference.partition(": ")
                                bid_part, comma, no_bid_part = statistics.partition(", ")
                                bid_label = "LG 응찰 사업 중 "
                                no_bid_label = "응찰 안 한 사업 중 "
                                if (separator and comma and bid_part.startswith(bid_label)
                                        and no_bid_part.startswith(no_bid_label)):
                                    bid_candidate = bid_part[len(bid_label):]
                                    no_bid_candidate = no_bid_part[len(no_bid_label):]
                                    bid_numbers = [part.strip() for part in bid_candidate.split("/")]
                                    no_bid_numbers = [part.strip() for part in no_bid_candidate.split("/")]
                                    if (len(bid_numbers) == len(no_bid_numbers) == 2
                                            and all(part.isdecimal() for part in bid_numbers + no_bid_numbers)):
                                        bid_value, no_bid_value = bid_candidate, no_bid_candidate
                                        notes.append(prefix)
                                if bid_value is None:
                                    notes.append(reference)
                            elif reference is not None:
                                notes.append(shown(reference))
                            if criterion.get("few_samples") or summary_item.get("few_samples"):
                                notes.append("사례 적음")
                            with st.container(key=f"detail_fitness_comparison_row_{index}"):
                                name_col, bid_col, no_bid_col, note_col = st.columns(
                                    [3.2, 2.3, 2.3, 2.2], gap="small", vertical_alignment="center"
                                )
                                name_col.write(shown(criterion.get("criterion")))
                                bid_col.write(shown(bid_value))
                                no_bid_col.write(shown(no_bid_value))
                                note_col.write(" · ".join(notes) if notes else "-")
                    if unmatched_summary:
                        st.markdown("**추가 기준표 사실 요약**")
                        for item in unmatched_summary:
                            st.write(
                                f"{shown(item.get('label'))} · {display(item.get('result'))}: "
                                f"{shown(item.get('fact'))}"
                            )
                            if item.get("reference"):
                                st.caption(f"기준표 비교값: {item['reference']}")
            if fit_summary.get("limits"):
                with st.expander("분석 한계·참고사항"):
                    for limit in fit_summary["limits"]:
                        st.write(f"• {limit}")

    with tab_ai:
        # AI 종합 의견
        st.markdown(
            '<style>'
            '.ai-opinion-line{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:4px 0 14px}'
            '.ai-opinion-note,.ai-info-note,.ai-question-source{font-size:12px;color:#8490A5;line-height:1.5}'
            '.ai-reason{border-top:1px solid #E0E6F0;padding-top:14px;margin-bottom:14px}'
            '.ai-reason-text,.ai-question-text{font-size:14px;font-weight:400;color:#253047;'
            'line-height:1.6;white-space:pre-wrap;overflow-wrap:anywhere}'
            '.ai-reason-text{margin-top:5px}'
            '.ai-info-note{margin:0 0 18px}'
            '.ai-questions-title{display:flex;align-items:center;gap:8px;margin:0 0 5px;'
            'font-weight:650;color:#253047}'
            '.ai-question-count{font-size:12px;font-weight:650;color:#8490A5;background:#F0F3F9;'
            'border-radius:999px;padding:2px 8px}'
            '.ai-question-row{border-top:1px solid #E0E6F0;padding:11px 0}'
            '.ai-question-source{margin-top:3px}'
            '</style>',
            unsafe_allow_html=True,
        )
        with st.container(border=True):
            st.subheader("AI 종합 의견")
            opinion = result.get("ai_opinion")
            st.markdown(
                '<div class="panel-label">AI 검토 의견</div>'
                '<div class="ai-opinion-line">'
                f'{ai_opinion_badge(opinion, result.get("status"), result.get("fitness"), eligibility)}'
                '<span class="ai-opinion-note">담당자 최종 결정과 별개의 AI 분석 결과</span>'
                '</div>'
                '<div class="ai-reason">'
                '<div class="panel-label">판단 이유</div>'
                f'<div class="ai-reason-text">{html.escape(display_text(result.get("reason_summary")))}</div>'
                '</div>'
                '<div class="ai-info-note">ⓘ AI 검토 의견은 분석 결과를 바탕으로 생성되며, '
                '일부 판단에는 원문 검증이 완료되지 않은 근거가 포함될 수 있습니다.</div>',
                unsafe_allow_html=True,
            )
            questions = result.get("questions") or []
            if questions:
                st.markdown(
                    '<div class="ai-questions-title">추가 확인사항'
                    f'<span class="ai-question-count">{len(questions)}</span></div>',
                    unsafe_allow_html=True,
                )
                for question in questions:
                    source_label = question.get("source_label")
                    source_html = (
                        f'<div class="ai-question-source">관련 요구사항: {html.escape(str(source_label))}</div>'
                        if source_label else ""
                    )
                    st.markdown(
                        '<div class="ai-question-row">'
                        f'<div class="ai-question-text">{html.escape(shown(question.get("question")))}</div>'
                        f'{source_html}</div>',
                        unsafe_allow_html=True,
                    )

# =========================================================
# UI04. 담당자 자격 확인 목록
# =========================================================
elif st.session_state.page == "human_review_list":

    st.markdown(
        '<style>'
        '.st-key-human_review_table{background:#fff;border:1px solid #E0E6F0;'
        'border-radius:10px;padding:8px 16px}'
        '.st-key-human_review_table .human-review-heading{color:#8490A5;font-size:12px;font-weight:650}'
        '.st-key-human_review_table [class*="st-key-human_review_row_"]{'
        'border-top:1px solid #E0E6F0;padding:10px 0}'
        '.st-key-human_review_table [class*="st-key-human_review_row_"] button{'
        'background:#3568E8!important;color:#fff!important}'
        '.human-review-name{color:#253047;font-size:14px;font-weight:600;line-height:1.45;'
        'overflow-wrap:anywhere}'
        '.human-review-cell{color:#253047;font-size:13px;line-height:1.45;overflow-wrap:anywhere}'
        '.human-review-meta{color:#8490A5;font-size:12px;line-height:1.4;margin-top:3px}'
        '</style>',
        unsafe_allow_html=True,
    )
    title_col, _ = st.columns([5, 1], vertical_alignment="bottom")
    with title_col:
        st.header("담당자 자격 확인")
        st.caption("자격 확인 과정에서 담당자의 확인이 필요한 공고입니다.")

    list_available = backend_healthy
    try:
        all_items = []
        offset = 0
        while backend_healthy:
            page = get_analysis_list(limit=50, offset=offset).get("items")
            if not isinstance(page, list):
                raise ValueError("분석 목록 응답을 확인할 수 없습니다.")
            all_items.extend(page)
            offset += len(page)
            if len(page) < 50:
                break
    except (APIError, ValueError) as exc:
        st.error(str(exc))
        list_available = False
        all_items = []

    waiting_items = [item for item in all_items if status_of(item) == "WAITING_HUMAN"]

    summary_col, _, _ = st.columns(3)
    summary_col.metric("참가 자격 확인 대기", len(waiting_items) if list_available else "-")

    if list_available and not waiting_items:
        st.info("현재 담당자 자격 확인이 필요한 공고가 없습니다.")

    if waiting_items:
        with st.container(key="human_review_table"):
            name_col, reason_col, deadline_col, status_col, action_col = st.columns(
                [3.2, 3.2, 1.8, 1.5, 1.3], gap="small"
            )
            for column, label in zip(
                (name_col, reason_col, deadline_col, status_col, action_col),
                ("공고명", "확인 필요 사유", "입찰 마감", "현재 상태", "작업"),
            ):
                column.markdown(f'<div class="human-review-heading">{label}</div>', unsafe_allow_html=True)
            for index, item in enumerate(waiting_items):
                deadline = deadline_state(item.get("deadline_at"))
                with st.container(key=f"human_review_row_{index}"):
                    name_col, reason_col, deadline_col, status_col, action_col = st.columns(
                        [3.2, 3.2, 1.8, 1.5, 1.3], gap="small", vertical_alignment="center"
                    )
                    name_col.markdown(
                        f'<div class="human-review-name">{html.escape(shown(item.get("name")))}</div>'
                        f'<div class="human-review-meta">{html.escape(shown(item.get("org")))} · '
                        f'{html.escape(shown(item.get("bid_no")))}</div>',
                        unsafe_allow_html=True,
                    )
                    reason_col.markdown(
                        f'<div class="human-review-cell">{html.escape(display_text(item.get("reason_summary")))}</div>',
                        unsafe_allow_html=True,
                    )
                    deadline_col.markdown(
                        f'<div class="human-review-cell">{html.escape(deadline["label"])}</div>'
                        f'<div class="human-review-meta">{html.escape(format_date(item.get("deadline_at")))}</div>',
                        unsafe_allow_html=True,
                    )
                    status_col.markdown(status_badge("WAITING_HUMAN"), unsafe_allow_html=True)
                    with action_col:
                        if st.button(
                            "검토하기",
                            key=f"human_review_{index}_{item.get('result_key')}",
                            use_container_width=True,
                        ):
                            go_human_review_detail(item)
                            st.rerun()


# =========================================================
# UI04. 담당자 자격 확인 상세
# =========================================================
elif st.session_state.page == "human_review_detail":

    st.markdown(
        '<style>'
        '.st-key-human_review_condition [data-testid="stVerticalBlock"]{gap:.5rem}'
        '.human-review-condition-title{font-size:15px;font-weight:650;color:#253047}'
        '.human-review-help{font-size:12px;color:#8490A5;line-height:1.5}'
        '.human-review-evidence-title{font-weight:650;color:#253047;overflow-wrap:anywhere}'
        '.human-review-evidence-quote{color:#253047;white-space:pre-wrap;overflow-wrap:anywhere;'
        'line-height:1.55;margin:8px 0}'
        '.human-review-file-name{font-size:14px;font-weight:600;color:#253047;'
        'overflow-wrap:anywhere;line-height:1.45}'
        '.human-review-file-meta{font-size:12px;color:#8490A5;overflow-wrap:anywhere;'
        'line-height:1.45;margin-top:3px}'
        '.st-key-human_review_attachment_list [class*="st-key-human_review_attachment_"]{'
        'border-top:1px solid #E0E6F0;padding:10px 0}'
        '.st-key-human_review_form [data-testid="stRadio"] [role="radiogroup"]{gap:8px}'
        '.st-key-human_review_form [data-testid="stTextArea"] textarea,'
        '.st-key-human_review_form [data-testid="stTextInput"] input{background:#fff!important}'
        '[data-testid="stVerticalBlock"]:is('
        '.st-key-human_review_notice,.st-key-human_review_requirements,'
        '.st-key-human_review_attachments,.st-key-human_review_saved,'
        '.st-key-human_review_form){background:var(--ui-surface)!important;'
        'border:1px solid var(--ui-line);border-radius:10px}'
        '.st-key-human_review_save button{background:#3568E8!important;'
        'border-color:#3568E8!important;color:#fff!important;justify-content:center!important}'
        '</style>',
        unsafe_allow_html=True,
    )
    if st.button("← 담당자 자격 확인 목록"):
        go_human_review_list()
        st.rerun()

    if not st.session_state.selected_bid:
        st.info("담당자 자격 확인 목록에서 공고를 선택해주세요.")
        st.stop()

    try:
        with st.spinner("담당자 자격 확인 정보를 조회하고 있습니다..."):
            detail = get_analysis(
                st.session_state.selected_bid,
                st.session_state.selected_bid_order,
            )
    except APIError as exc:
        st.error(str(exc))
        st.stop()

    result = detail.get("result") or {}
    notice = result.get("notice") or st.session_state.selected_notice or {}
    eligibility = result.get("eligibility") or {}
    current_status = status_of({
        "status": result.get("status"),
        "workflow_status": detail.get("workflow_status"),
    })
    current_stage = result.get("stage") or (detail.get("progress") or {}).get("stage")
    deadline = deadline_state(notice.get("deadline_at"))
    attachments = result.get("attachments") or []
    attachments_by_id = {item.get("file_id"): item for item in attachments if item.get("file_id")}

    def show_human_review_evidence(evidence):
        with st.expander("근거 보기"):
            evidence = evidence if isinstance(evidence, dict) else {}
            quote = evidence.get("quote")
            if not isinstance(quote, str) or not quote.strip() or quote.strip() == "-":
                st.info("확인 가능한 원문 근거가 없습니다. 공고문 원본의 입찰 참가자격 조항을 직접 확인한 후 담당자 판단을 진행해 주세요.")
                return
            source = evidence.get("source")
            file_id = evidence.get("file_id")
            attachment = attachments_by_id.get(file_id) or {}
            if source == "SCREEN":
                heading = evidence_location(evidence) if evidence.get("label") else display(source)
            else:
                heading = attachment.get("file_name") or display(source)
                location = evidence_location(evidence)
                if location not in heading:
                    heading = f"{heading} · {location}"
            st.markdown(
                f'<div class="human-review-evidence-title">{html.escape(shown(heading))}</div>',
                unsafe_allow_html=True,
            )
            st.markdown(
                f'<div class="human-review-evidence-quote">{html.escape(shown(quote))}</div>',
                unsafe_allow_html=True,
            )
            st.caption(
                f"출처: {display(source)} · 파일 ID: {shown(file_id)}"
            )
            attachment_url = valid_http_url(attachment.get("url"))
            if attachment_url:
                st.markdown(f"[원문 열기]({attachment_url})")
            if evidence.get("verified") is False:
                st.warning("원문 검증 실패")
            elif evidence.get("verified") is True:
                st.caption("원문 검증 완료")
            elif source == "SCREEN":
                st.caption("나라장터 화면 근거 · 문서 원문 대조 대상 아님")
            else:
                st.caption("원문 검증 상태 미확인")

    with st.container(border=True, key="human_review_notice"):
        st.markdown(
            f'<div class="notice-title">{html.escape(shown(notice.get("name")))}</div>'
            f'<div class="notice-meta">{html.escape(shown(notice.get("org")))} · '
            f'{html.escape(shown(notice.get("bid_no") or st.session_state.selected_bid))}</div>',
            unsafe_allow_html=True,
        )
        notice_source_url = valid_http_url(notice.get("source_url"))
        if notice_source_url:
            st.markdown(f"[나라장터 공고 원문 열기]({notice_source_url})")
        status_col, stage_col, deadline_col = st.columns(3)
        with status_col:
            panel_status("현재 상태", current_status)
        with stage_col:
            panel_stage("현재 단계", current_stage)
        with deadline_col:
            panel_field("입찰 마감", deadline["label"])
            if notice.get("deadline_at"):
                st.caption(format_date(notice.get("deadline_at")))

    left_col, right_col = st.columns([7, 3], gap="medium")
    with left_col:
        with st.container(border=True, key="human_review_requirements"):
            st.subheader("확인 필요 조건")
            waiting_reason = eligibility.get("waiting_reason") or result.get("reason_summary")
            st.caption(f"확인 필요 사유: {display_text(waiting_reason)}")
            conditions = eligibility.get("conditions") or []
            needs_check = [condition for condition in conditions if condition.get("verdict") == "NEEDS_CHECK"]
            pending = [condition for condition in conditions if condition.get("verdict") == "PENDING"]
            review_conditions = needs_check + pending
            if not review_conditions:
                st.info("확인이 필요한 조건 정보가 없습니다.")
            for index, condition in enumerate(review_conditions):
                with st.container(key=f"human_review_condition_{index}"):
                    st.divider()
                    name_col, verdict_col = st.columns([4, 1.5], vertical_alignment="center")
                    name_col.markdown(
                        f'<div class="human-review-condition-title">'
                        f'{html.escape(shown(condition.get("item_label")))}</div>',
                        unsafe_allow_html=True,
                    )
                    verdict_col.markdown(
                        badge(human_review_display(condition.get("verdict")), "WAITING_HUMAN"),
                        unsafe_allow_html=True,
                    )
                    screen_col, document_col = st.columns(2, gap="small")
                    with screen_col:
                        panel_field("나라장터 화면값", condition.get("screen_text"))
                    with document_col:
                        panel_field("공고문 분석 내용", display_text(condition.get("doc_text")))
                    panel_field("판정 상태", human_review_display(condition.get("match")))
                    show_human_review_evidence(condition.get("evidence"))

        if attachments:
            with st.container(border=True, key="human_review_attachments"):
                st.subheader("첨부파일 및 원문")
                with st.container(key="human_review_attachment_list"):
                    for index, attachment in enumerate(attachments):
                        with st.container(key=f"human_review_attachment_{index}"):
                            icon_col, file_col, link_col = st.columns(
                                [0.5, 5, 1.4], gap="small", vertical_alignment="center"
                            )
                            icon_col.markdown("📄")
                            file_col.markdown(
                                f'<div class="human-review-file-name">'
                                f'{html.escape(shown(attachment.get("file_name")))}</div>'
                                f'<div class="human-review-file-meta">'
                                f'{html.escape(display(attachment.get("kind")))} · '
                                f'페이지 수 {html.escape(info_value(attachment.get("page_count")))} · '
                                f'{html.escape(display(attachment.get("parse_status")))}</div>',
                                unsafe_allow_html=True,
                            )
                            attachment_url = valid_http_url(attachment.get("url"))
                            if attachment_url:
                                link_col.markdown(f"[원문 열기]({attachment_url})")
                            if attachment.get("fail_reason"):
                                st.caption(f"파싱 실패 사유: {attachment['fail_reason']}")

    review_key = f"{st.session_state.selected_bid}_{st.session_state.selected_bid_order}"
    decision_key = f"human_decision_{review_key}"
    reason_key = f"human_reason_{review_key}"
    reviewer_key = f"human_reviewer_{review_key}"
    note_key = f"human_note_{review_key}"
    saving_key = f"human_review_saving_{review_key}"
    feedback_key = f"human_review_feedback_{review_key}"

    with right_col:
        feedback = st.session_state.pop(feedback_key, None)
        if feedback:
            st.success(feedback["message"])

        current_tracking = st.session_state.human_review_tracking.get(review_key)
        if current_tracking:
            update_human_review_tracking(current_tracking, detail)
            current_tracking["last_checked_at"] = monotonic()
            st.session_state.human_review_tracking[review_key] = current_tracking

        saved_review = detail.get("human_review")
        if isinstance(saved_review, dict):
            with st.container(border=True, key="human_review_saved"):
                st.subheader("저장된 자격 확인 결과")
                panel_field("저장된 판단", human_decision_display(saved_review.get("decision")))
                panel_field("판단 사유", saved_review.get("reason"))
                panel_field("검토자", saved_review.get("reviewer"))
                panel_field("추가 메모", saved_review.get("reviewer_note"))

        if current_tracking:
            show_human_review_progress(
                review_key,
                st.session_state.selected_bid,
                st.session_state.selected_bid_order,
            )

        with st.container(border=True, key="human_review_form"):
            st.subheader("담당자 자격 확인")
            st.markdown(
                '<div class="human-review-help">이 판단은 입찰 참여에 대한 최종 결정이 아닌 '
                '참가 자격 확인 결과입니다.</div>',
                unsafe_allow_html=True,
            )
            selected_decision = st.radio(
                "자격 확인 결과",
                ["자격 확인 후 진행", "판단 보류", "참여 불가"],
                horizontal=False,
                index=None,
                key=decision_key,
            )
            reason = st.text_area("판단 사유 *", key=reason_key)
            reviewer = st.text_input("검토자", key=reviewer_key)
            reviewer_note = st.text_area("추가 메모", key=note_key)
            workflow_allows_review = (
                current_status == "WAITING_HUMAN"
                and detail.get("workflow_status") == "human_review_required"
            )
            save_clicked = st.button(
                "판단 저장",
                key="human_review_save",
                type="primary",
                disabled=(
                    not backend_healthy
                    or st.session_state.get(saving_key, False)
                    or bool(current_tracking and current_tracking.get("active"))
                    or not workflow_allows_review
                ),
                use_container_width=True,
            )
            if not workflow_allows_review:
                st.caption("현재 Backend 상태에서는 담당자 자격 확인 결과를 저장할 수 없습니다.")

            if save_clicked:
                backend_decision = HUMAN_DECISION_VALUES.get(selected_decision)
                if backend_decision is None:
                    st.error("자격 확인 결과를 선택해주세요.")
                elif not reason.strip():
                    st.error("판단 사유를 입력해주세요.")
                else:
                    st.session_state[saving_key] = True
                    review_saved = False
                    try:
                        with st.spinner("담당자 자격 확인 결과를 저장하고 있습니다."):
                            review_response = submit_human_review(
                                bid_no=st.session_state.selected_bid,
                                bid_order=st.session_state.selected_bid_order,
                                decision=backend_decision,
                                reason=reason,
                                reviewer_note=reviewer_note,
                                reviewer=reviewer,
                            )
                        st.session_state[feedback_key] = {
                            "message": HUMAN_REVIEW_SUCCESS_MESSAGES[backend_decision],
                            "response": review_response,
                        }
                        response_workflow = review_response.get("workflow_status")
                        tracking_status = (
                            "RUNNING"
                            if response_workflow in ACTIVE_WORKFLOWS
                            else current_status
                        )
                        st.session_state.human_review_tracking[review_key] = {
                            "decision": backend_decision,
                            "next_action": review_response.get("next_action"),
                            "workflow_status": response_workflow,
                            "request_id": review_response.get("request_id"),
                            "active": backend_decision in {"continue", "exclude"},
                            "status": tracking_status,
                            "stage": current_stage,
                            "detail": detail,
                            "last_checked_at": 0.0,
                            "error": None,
                        }
                        review_saved = True
                    except APIError as exc:
                        st.error(human_review_error(exc))
                    except ValueError as exc:
                        st.error(str(exc))
                    except Exception as exc:
                        st.error(
                            "담당자 자격 확인 결과 저장에 실패했습니다. "
                            f"{str(exc) or type(exc).__name__}"
                        )
                    finally:
                        st.session_state[saving_key] = False
                    if review_saved:
                        st.rerun()


# =========================================================
# 최종 검토 및 결정
# =========================================================
elif st.session_state.page == "final_review":

    st.markdown(
        """
        <div class="final-review-scope" aria-hidden="true"></div>
        <style>
        [data-testid="stMain"]:has(.final-review-scope) {
            --final-blue: #2563EB;
            --final-blue-border: #BFDBFE;
        }
        [data-testid="stMain"]:has(.final-review-scope)
        .st-key-final_review_table [class*="st-key-final_open_"] button,
        [data-testid="stMain"]:has(.final-review-scope)
        .st-key-final_review_table [class*="st-key-final_open_"] button:hover:not(:disabled),
        [data-testid="stMain"]:has(.final-review-scope)
        [class*="st-key-final_full_analysis_"] button,
        [data-testid="stMain"]:has(.final-review-scope)
        [class*="st-key-final_full_analysis_"] button:hover:not(:disabled) {
            background: #3568E8 !important;
            border-color: #3568E8 !important;
            color: #FFFFFF !important;
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            text-align: center !important;
        }
        [data-testid="stMain"]:has(.final-review-scope)
        [data-testid="stFormSubmitButton"] button:is([kind], :not([kind])),
        [data-testid="stMain"]:has(.final-review-scope)
        [data-testid="stFormSubmitButton"] button:is([kind], :not([kind])):hover:not(:disabled) {
            background: #3568E8 !important;
            border-color: #3568E8 !important;
            color: #FFFFFF !important;
        }
        [data-testid="stMain"]:has(.final-review-scope) [data-testid="stTextInput"] input:focus,
        [data-testid="stMain"]:has(.final-review-scope) [data-testid="stTextArea"] textarea:focus {
            border-color: var(--final-blue) !important;
            box-shadow: 0 0 0 1px var(--final-blue-border) !important;
        }
        .st-key-final_review_table .final-review-name {
            color: var(--ui-ink);
            font-size: 14px;
            font-weight: 600;
            line-height: 1.5;
            overflow-wrap: anywhere;
        }
        .st-key-final_review_table .final-ai-cell {
            display: flex;
            align-items: center;
            justify-content: flex-start;
        }
        .st-key-final_review_summary .final-review-ai-opinion {
            margin-bottom: 18px;
        }
        [data-testid="stVerticalBlock"].st-key-final_review_notice,
        [data-testid="stVerticalBlock"].st-key-final_review_summary,
        [data-testid="stVerticalBlock"].st-key-final_decision_card {
            background: var(--ui-surface) !important;
            border: 1px solid var(--ui-line);
            border-radius: 10px;
        }
        .st-key-final_decision_card [data-testid="stRadio"] [role="radiogroup"] {
            gap: 8px;
        }
        .st-key-final_decision_card [data-testid="stTextArea"] textarea,
        .st-key-final_decision_card [data-testid="stTextInput"] input {
            background: #fff !important;
        }
        .final-review-list-divider {
            border: 0;
            border-top: 1px solid var(--ui-line);
            margin: 0;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    title_col, _ = st.columns([5, 1], vertical_alignment="bottom")
    with title_col:
        st.header("최종 검토 및 결정")
        st.caption("분석 완료 공고의 AI 의견을 확인하고 담당자 결정을 저장합니다.")
        st.caption("대상 목록은 일반 분석 API 응답을 UI에서 선별합니다. 서버는 최종 결정 대상 적격성을 검증하지 않습니다.")

    final_list_available = backend_healthy
    try:
        all_items = []
        offset = 0
        while backend_healthy:
            page = get_analysis_list(limit=50, offset=offset).get("items")
            if not isinstance(page, list):
                raise ValueError("분석 목록 응답을 확인할 수 없습니다.")
            all_items.extend(page)
            offset += len(page)
            if len(page) < 50:
                break
    except (APIError, ValueError) as exc:
        st.error(str(exc))
        final_list_available = False
        all_items = []

    # The list is only a preliminary filter. Detail is checked again before POST.
    candidates = [
        item for item in all_items
        if item.get("status") == "DONE"
        and item.get("workflow_status") in {"completed", *FINAL_WORKFLOW_STATUSES}
        and item.get("bid_no")
    ]
    st.markdown('<hr class="final-review-list-divider">', unsafe_allow_html=True)
    with st.container(key="final_review_summary_metric"):
        summary_col, _, _, _ = st.columns(4)
        summary_col.metric(
            "최초 검토 대기",
            sum(not item.get("final_decision") for item in candidates) if final_list_available else "-",
        )
    if not backend_healthy:
        st.warning("Backend 연결 후 검토 대상과 상세 결과를 조회할 수 있습니다.")
    elif not candidates:
        st.info("현재 페이지에 분석 완료 공고가 없습니다.")

    with st.container(key="final_review_table"):
        name_col, ai_col, score_col, decision_col, action_col = st.columns(
            [3.2, 2.0, 1.5, 1.4, 1.2], gap="small"
        )
        for column, label in zip(
            (name_col, ai_col, score_col, decision_col, action_col),
            ("공고명 / 공고번호", "AI 종합 의견", "참여 적합도 점수", "최종 결정", "작업"),
        ):
            column.markdown(
                f'<span class="analysis-list-heading">{label}</span>',
                unsafe_allow_html=True,
            )
        for index, item in enumerate(candidates):
            with st.container(key=f"final_review_row_{index}"):
                name_col, ai_col, score_col, decision_col, action_col = st.columns(
                    [3.2, 2.0, 1.5, 1.4, 1.2], gap="small", vertical_alignment="center"
                )
                name_col.markdown(
                    f'<div class="final-review-name">{html.escape(shown(item.get("name")))}</div>'
                    f'<div class="notice-meta">{html.escape(shown(item.get("bid_no")))} · '
                    f'차수 {html.escape(shown(item.get("bid_order")))}</div>',
                    unsafe_allow_html=True,
                )
                ai_opinion = item.get("ai_opinion")
                with ai_col:
                    st.html(
                        '<div class="final-ai-cell">'
                        f'{ai_opinion_badge(ai_opinion, item.get("status"))}</div>'
                    )
                score_col.write(shown(item.get("score")))
                decision = item.get("final_decision")
                if decision:
                    decision_col.markdown(
                        badge(final_decision_display(decision), FINAL_DECISION_STATUSES.get(decision)),
                        unsafe_allow_html=True,
                    )
                else:
                    decision_col.write("미결정")
                with action_col:
                    if st.button("재검토" if decision else "검토하기", key=f"final_open_{item.get('result_key')}",
                                 use_container_width=True):
                        st.session_state.selected_bid = item["bid_no"]
                        st.session_state.selected_bid_order = item.get("bid_order") or "000"
                        st.session_state.selected_notice = item
                        st.rerun()

    if st.session_state.selected_bid:
        bid_no = st.session_state.selected_bid
        bid_order = st.session_state.selected_bid_order
        selected_key = f"{bid_no}_{bid_order}"
        st.divider()
        st.subheader("공고 최종 검토")
        try:
            detail = get_analysis(bid_no, bid_order)
        except APIError as exc:
            st.error(str(exc))
            detail = None

        if detail is not None:
            result = detail.get("result") or {}
            notice = result.get("notice") or st.session_state.selected_notice or {}
            existing = detail.get("final_decision") or {}
            eligible = final_review_eligible(detail)
            with st.container(border=True, key="final_review_notice"):
                st.markdown(
                    f'<div class="notice-title">{html.escape(shown(notice.get("name")))}</div>'
                    f'<div class="notice-meta">{html.escape(shown(notice.get("org")))} · '
                    f'{html.escape(bid_no)} · 차수 {html.escape(bid_order)}</div>',
                    unsafe_allow_html=True,
                )
                deadline_col, status_col = st.columns(2)
                with deadline_col:
                    panel_field("입찰 마감", format_date(notice.get("deadline_at")))
                with status_col:
                    panel_status("분석 상태", result.get("status"))
                source_url = valid_http_url(notice.get("source_url"))
                if source_url:
                    st.markdown(f"[공고 원문 열기]({source_url})")

            eligibility = result.get("eligibility") or {}
            fitness = result.get("fitness") or {}
            fit_summary = result.get("fit_summary") or {}
            score = fit_summary.get("score")
            opinion = result.get("ai_opinion")
            left_col, right_col = st.columns([7, 3], gap="medium")
            with left_col:
                with st.container(border=True, key="final_review_summary"):
                    st.subheader("AI 분석 핵심 요약")
                    st.markdown(
                        '<div class="panel-label">AI 종합 의견</div>'
                        f'<div class="notice-title final-review-ai-opinion">{ai_opinion_badge(opinion, result.get("status"), fitness, eligibility) if opinion else badge("의견 없음")}</div>'
                        '<div class="panel-label">핵심 판단 사유</div>'
                        f'<div class="panel-value">{html.escape(display_text(result.get("reason_summary")) if result.get("reason_summary") else "판단 사유 없음")}</div>',
                        unsafe_allow_html=True,
                    )
                    qualification_col, score_col, grade_col = st.columns(3)
                    with qualification_col:
                        panel_field("참가 자격 판정", display(eligibility.get("overall")))
                    with score_col:
                        panel_field("적합도 점수", shown(score) if score is not None else "미산출")
                    with grade_col:
                        panel_field("적합도 판정", display(fitness.get("opinion")) if fitness.get("opinion") else "정보 없음")
                    if st.button("전체 분석 결과 보기", key=f"final_full_analysis_{selected_key}"):
                        go_detail({**notice, "bid_no": bid_no, "bid_order": bid_order})
                        st.rerun()

            with right_col:
                with st.container(border=True, key="final_decision_card"):
                    st.subheader("담당자 최종 결정")
                    if existing:
                        panel_field("기존 결정", final_decision_display(existing.get("decision")),
                                    FINAL_DECISION_STATUSES.get(existing.get("decision")))
                        panel_field("결정 사유", existing.get("reason"))
                        panel_field("결정 담당자", existing.get("decided_by"))
                        panel_field("결정 시각", format_date(existing.get("decided_at")))
                        st.warning("새 결정을 제출하면 이 공고·차수의 기존 결정이 덮어써집니다. 변경 이력은 저장되지 않습니다.")
                    if not eligible:
                        st.warning("최신 상세 분석이 완료 상태가 아니므로 최종 결정을 제출할 수 없습니다.")

                    with st.form(f"final_decision_form_{selected_key}", border=False):
                        choice = st.radio("최종 결정", ["진행", "보류", "제외"], index=None)
                        reason = st.text_area("결정 사유 *")
                        decided_by = st.text_input("결정 담당자 *")
                        reviewer_note = st.text_area("추가 검토 메모")
                        if existing:
                            overwrite_confirmed = st.checkbox("기존 결정을 덮어쓰는 것을 확인했습니다.")
                        else:
                            overwrite_confirmed = True
                        st.caption("AI 종합 의견과 다른 결정을 내리는 경우 판단 차이의 이유를 결정 사유에 적어주세요.")
                        submitted = st.form_submit_button(
                            "최종 결정 제출", type="primary", use_container_width=True,
                            disabled=not backend_healthy or not eligible
                            or st.session_state.get("final_decision_saving", False),
                        )

                    if submitted:
                        decision_value = {"진행": "proceed", "보류": "hold", "제외": "exclude"}.get(choice)
                        if decision_value is None:
                            st.error("최종 결정을 선택해주세요.")
                        elif not reason.strip() and not decided_by.strip():
                            st.error("결정 사유와 담당자를 입력해 주세요.")
                        elif not reason.strip():
                            st.error("결정 사유를 입력해 주세요.")
                        elif not decided_by.strip():
                            st.error("결정 담당자를 입력해 주세요.")
                        elif not overwrite_confirmed:
                            st.error("기존 결정 덮어쓰기를 확인해주세요.")
                        else:
                            st.session_state.final_decision_saving = True
                            try:
                                # Recheck immediately before POST; list data can be stale.
                                latest = get_analysis(bid_no, bid_order)
                                if not final_review_eligible(latest):
                                    st.error("최신 분석 상태가 완료가 아닙니다. 결정은 제출되지 않았습니다.")
                                elif latest.get("final_decision") and not overwrite_confirmed:
                                    st.error("기존 결정이 확인되었습니다. 다시 확인한 뒤 제출해주세요.")
                                elif (latest.get("final_decision") or {}) != existing:
                                    st.error("기존 결정이 변경되었습니다. 최신 내용을 확인한 뒤 다시 제출해주세요.")
                                else:
                                    submit_final_decision(
                                        bid_no, bid_order, decision_value, reason,
                                        decided_by, reviewer_note,
                                    )
                                    saved = get_analysis(bid_no, bid_order)
                                    saved_decision = saved.get("final_decision") or {}
                                    expected_status = FINAL_DECISION_STATUSES[decision_value]
                                    if (saved_decision.get("decision") == decision_value
                                            and saved_decision.get("reason") == reason.strip()
                                            and saved_decision.get("decided_by") == decided_by.strip()
                                            and saved.get("workflow_status") == expected_status):
                                        st.success("재조회로 최종 결정과 상태를 확인했습니다.")
                                        st.rerun()
                                    else:
                                        st.warning("제출 응답 이후 저장 결과를 확인하지 못했습니다. 새로고침하여 상태를 확인해주세요.")
                            except APIError as exc:
                                st.error(str(exc))
                            except ValueError as exc:
                                st.error(str(exc))
                            finally:
                                st.session_state.final_decision_saving = False


