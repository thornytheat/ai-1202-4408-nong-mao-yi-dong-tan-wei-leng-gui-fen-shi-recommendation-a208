# 农贸移动摊位冷柜分时推荐的数据处理

- 领域 AI/ML / 搜索与推荐

## 功能模块

| 模块 | 操作 | 对外入口 | 核心文件 | 测试 |
|---|---|---|---|---|
| M1 词典与上下文 | 输入“摊位冷柜”，查找当前有效叫法“共享冷藏”并保留位置。 | lexicon | `src/stallchill/chill_request/contracts.py` `src/stallchill/chill_request/phrases.py` `src/stallchill/chill_request/service.py` | `tests/test_chill_request.py` |
| M2 目录增量与签发 | 市场冷柜管理员隔离坏行，签发或恢复移动摊位共享冷柜取用档期相关名册。 | stage、publish、restore | `src/stallchill/market_coolers/contracts.py` `src/stallchill/market_coolers/changes.py` `src/stallchill/market_coolers/service.py` | `tests/test_market_coolers.py` |
| M3 准入和限制 | 消毒时段禁用，独立托盘数保留给请求摊位。窗口与限制版本按请求时刻读取。 | restrictions | `src/stallchill/temperature_slots/contracts.py` `src/stallchill/temperature_slots/eligibility.py` `src/stallchill/temperature_slots/service.py` | `tests/test_temperature_slots.py` |
| M4 候选发现 | 在可见条目上构建倒排表，结合当前业务的第二个候选来源。 | chill | `src/stallchill/cabinet_lookup/contracts.py` `src/stallchill/cabinet_lookup/matching.py` `src/stallchill/cabinet_lookup/service.py` | `tests/test_cabinet_lookup.py` |
| M5 特征兼容 | 按采样和到达双时点读取周转分钟，并提供明确的目录兜底。 | observations | `src/stallchill/turnaround_feed/contracts.py` `src/stallchill/turnaround_feed/history.py` `src/stallchill/turnaround_feed/service.py` | `tests/test_turnaround_feed.py` |
| M6 业务裁决 | 按照目录、匹配证据和实测信号编排满足温区和周转时限的冷柜组合。 | chill | `src/stallchill/stall_rotation/contracts.py` `src/stallchill/stall_rotation/selection.py` `src/stallchill/stall_rotation/service.py` | `tests/test_stall_rotation.py` |
| M7 签发和回读 | 生成满足温区和周转时限的冷柜组合的可追溯摘要，根据实时生效版本校验反馈与回读。 | receipt、feedback | `src/stallchill/locker_advice/contracts.py` `src/stallchill/locker_advice/audit.py` `src/stallchill/locker_advice/service.py` | `tests/test_locker_advice.py` |
| M8 漏荐复核 | 从已签发回执发起复核，按回执自身时刻重放目录、限制、检索与观测，逐柜裁定漏荐并隔离被撤回或迟到的证据。 | missed-review、retraction | `src/stallchill/missed_review/contracts.py` `src/stallchill/missed_review/adjudication.py` `src/stallchill/missed_review/service.py` | `tests/test_missed_review.py` `tests/test_missed_review_http.py` |

## 边界与回归验证

| 编号 | 场景 | 常见错误 | 处理方式 | 实现 | 用例 |
|---|---|---|---|---|---|
| TRAP-19 | 同一短语有多个词条 | 解析顺序左右最终词 | 显式优先级和稳定平局规则 | `src/stallchill/chill_request/service.py` | `tests/test_chill_request.py::TestGlossary::test_competing_rules_have_deterministic_priority` |
| TRAP-23 | 相邻窗口共用边界 | 边界时刻重复放行 | 按半开区间读取有效窗口 | `src/stallchill/temperature_slots/eligibility.py` | `tests/test_temperature_slots.py::TestEligibility::test_adjacent_windows_are_half_open` |
| TRAP-26 | 两位审核员准备同一版增量 | 迟到签发覆盖新目录 | 发布时比较目录世代 | `src/stallchill/market_coolers/service.py` | `tests/test_market_coolers.py::TestEdition::test_concurrent_review_cannot_overwrite_newer_generation` |
| TRAP-35 | 准入条件过滤全部候选 | 空候选仍计算相关性或回退旧结果 | 掩码后无结果直接返回原因 | `src/stallchill/cabinet_lookup/service.py` | `tests/test_service_entry.py::TestBusinessEntry::test_rollback_must_not_resurrect_suspended_result` |
| TRAP-42 | 特征已采集但请求时尚未交付 | 事后看到的读数改变历史顺序 | 同时检查采样与接收时刻 | `src/stallchill/turnaround_feed/history.py` | `tests/test_turnaround_feed.py::TestSignal::test_future_and_late_arrival_never_enter_early_decision` |
| TRAP-43 | 可见目录为空或没有相关条目 | 空集上错误打分 | 为全过滤与无召回分别编码 | `src/stallchill/cabinet_lookup/service.py` | `tests/test_cabinet_lookup.py::TestRecall::test_empty_corpus_and_zero_relevant_terms_are_distinct` |
| TRAP-45 | 混用全角标识、组合重音与符号 | 替换时偏移落在相邻词 | 每个词保留原文位置范围 | `src/stallchill/chill_request/phrases.py` | `tests/test_chill_request.py::TestGlossary::test_original_offsets_with_fullwidth_and_combining_mark` |
| TRAP-50 | 两个通道原始分数尺度不同 | 原始分值较大的路线盖过其他候选 | 按名次融合并用固定输入对账 | `src/stallchill/cabinet_lookup/matching.py` | `tests/test_cabinet_lookup.py::TestRecall::test_reciprocal_rank_resists_raw_score_scale` |
| TRAP-53 | 无关的长查询和当前请求混跑 | 跨请求状态影响当前分数 | 每个查询用自己的词集合与上下文 | `src/stallchill/cabinet_lookup/service.py` | `tests/test_cabinet_lookup.py::TestRecall::test_prior_query_does_not_change_scores_for_current_request` |
| TRAP-54 | 更新词典、目录或权限后继续使用旧回执 | 新版本仍返回旧候选或旧证据 | 为索引键和回执绑定上游版本 | `src/stallchill/locker_advice/audit.py` | `tests/test_locker_advice.py::TestReceipt::test_stale_receipt_rejected_even_on_repeat` |
| TRAP-57 | 晚到观测入账后重写历史回执 | 事后到达的读数改变当班推荐与复核依据 | 复核按回执 `as_of` 重放，迟到读数只标记 `evidence_pending`，原回执经 `readback=as_issued` 原样回读 | `src/stallchill/missed_review/adjudication.py` | `tests/test_missed_review.py::TestMissedReviewAdjudication::test_late_arriving_observation_keeps_finding_pending_without_blocking_others` |
| TRAP-58 | 周转读数撤回后仍被复核引用 | 用已撤回读数签发漏荐结论 | 撤回记录与观测唯一键比对，命中证据降级 `evidence_voided`，不再签结论 | `src/stallchill/missed_review/adjudication.py` | `tests/test_missed_review.py::TestMissedReviewAdjudication::test_retracted_observation_voids_its_conclusion_but_not_the_shift` |
| TRAP-59 | 并发重试同一复核单 | 重复签发或结论互相覆盖 | 复核单 `(principal, review_id)` 唯一约束配合写事务，首签落库、其余返回 `duplicate` | `src/stallchill/missed_review/service.py` | `tests/test_missed_review.py::TestMissedReviewLifecycle::test_concurrent_retries_issue_a_single_verdict` |
| TRAP-60 | 撤回未入选柜读数却复核整场 | 证据齐全的其他柜被待核柜拖住 | 范围收窄到该柜及其同温区名额相关柜，逐柜独立裁定、可部分签发 | `src/stallchill/missed_review/adjudication.py` | `tests/test_missed_review.py::TestMissedReviewAdjudication::test_retraction_of_non_selected_cooler_scopes_review_to_its_zone` |

版本、金额和数量均以响应中的来源数据复核。单候选倒排分数与解析式对账，放大一路分数后名次融合结果须保持稳定。

## 漏荐复核裁定口径

- 复核从回执发起，以回执 `as_of` 时刻的目录、词典、限制和观测世代重放；裁决文档在 `binding.as_of_editions` 固定这些版本，回读时可逐项核对依据。
- 每个候选柜独立给出状态：`missed_recommendation_confirmed`（可签发）、`no_missed_recommendation`、`evidence_pending`（读数迟到或仅有目录兜底）、`evidence_voided`（依据读数已撤回）。
- 可签发条件：柜在当刻可召回、通过准入与周转时限、未入选仅因同温区名额（`group_cap`）已占满，且具备非兜底的有效观测。
- 一柜待核不阻塞其他柜；`signable` 与 `blocked` 分别列出，支持部分签发。
- 撤回未入选柜读数时，复核范围只含该柜与同温区柜；撤回入选柜读数时保留整场范围。
- 原回执永不改写。普通回读仍按 TRAP-54 校验现行版本（换版返回 `edition_changed`）；复核证据通过 `GET /api/chill/receipt?request_id=…&readback=as_issued` 读取签发时原文。
