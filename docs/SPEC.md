# 农贸移动摊位冷柜分时推荐接口约定

## 查询

请求使用 JSON 对象。`request_id` 在同一读者下唯一，完全相同的重试读取已签发回执。`subject` 关联同一次业务，`text` 是原始查询。`district`、`category` 可限制地区与温度分区，`tray_count` 描述请求规格。`amount` 与 `limit` 为正整数。`from_request` 关联本读者同一业务的前序回执。

`at` 是 UTC Unix 秒，可省略。目录、词典和观测取当时版本。历史请求仍需通过现在的授权和禁令。目录条目、关闭令和有效期均使用 `[opens, closes)`。

## 目录与限制

一个目录条目由 `identifier`、`title`、`detail`、`source`、`district`、`category`、`tags`、`audience`、`opens`、`closes`、`capacity`、`tray_count`、`quality`、`fallback`、`flags` 和 `partner` 给出。`sequence` 为来源端单调游标，`upsert` 替换条目，`withdraw` 保留游标并移出当前目录。`fallback` 的单位为 min，在没有可用观测时使用。消毒时段禁用，独立托盘数保留给请求摊位。

`POST /api/admin/stage` 使用 `draft, expected_generation, changes` 准备增量，`publish` 使用 `draft, effective_at` 签发，`restore` 使用 `target_generation, expected_generation, effective_at` 恢复旧内容并保留当前游标。相同编号和版本的相同操作可重试，提交到旧世代会得到 409。`restrictions` 用 `rules` 全量替换现行限制，包含 `kind, selector, subject, opens, closes, reason`。授权的 `subject` 为 `principal:role`，角色须出现在条目 `audience`。

## 检索与在线特征

主通道采用稀有词覆盖，只统计可见且通过准入的目录。第二候选来源为 `phrase_chain`。系统以 `weight / (rrf_floor + rank)` 合并两个通道，原始分数不跨通道直接比较。名次和平分按标识稳定打破。

`observations` 用 `rows` 追加 `turnaround`，包含 `identifier, field, sampled, received, schema, unit, value, origin`。`lexicon` 用 `entries` 提交 `source, target, priority, scope`。两者均带 `expected_generation` 与 `effective_at`。第 2 版使用 min，第 1 版的 s 按 `legacy_factor` 转换。采样与交付两时刻都不晚于查询时才可用，并受 `feature_ttl` 约束。选择最近截面中的保守分位点，不将单个延迟事件重复计入。

## 签发与反馈

`locker_rotation` 是最终列表，`selection` 是给农贸市场值班员的业务摘要。`rejected` 给出过滤原因汇总，未授权条目不参与候选统计。`binding` 记录目录、词典、限制和观测版本。上游换版后旧回执返回 `edition_changed`，客户端以新请求编号重新查询。反馈字段为 `request_id, action_id, kind, item_id, note`，同一 `action_id` 可安全重试。

## 漏荐复核与读数撤回

`POST /api/chill/missed-review` 从已签发回执发起漏荐复核，字段为 `review_id, request_id`，可选 `at`（不晚于当前时刻，默认取回执 `as_of`）与 `focus`（限定单个冷柜，自动扩到其温区）。同一读者下 `review_id` 唯一：相同请求重试返回已存裁决并带 `duplicate: true`，参数不同返回 409 `review_conflict`。复核单在写事务内首签落库，并发重试只签发一次。

裁决按回执自身时刻重放，`binding.as_of_editions` 固定目录、词典、限制和观测世代，`binding.retrieval_key` 固定检索输入。每个候选柜给出独立状态：

- `missed_recommendation_confirmed`：可召回、通过准入和周转时限，仅因同温区名额占满未入选，且有非兜底有效观测。
- `no_missed_recommendation`：已入选、未召回、准入不通过或未受名额影响。
- `evidence_pending`：当刻只有目录兜底，或读数在决策后才到达（`late_observation_available`）。
- `evidence_voided`：该柜结论所依据的周转读数已被撤回。
- `record_unavailable`：复核时刻目录中已无该柜记录，无法裁定；汇总到顶层 `unverifiable`，不进入 `blocked`。

顶层 `signable` 与 `blocked` 分别汇总可签发与待核柜，单柜待核不阻塞其他柜。`GET /api/chill/missed-review?review_id=…` 回读裁决，`findings[].evidence` 与 `basis` 给出依据。

`POST /api/admin/retraction`（需操作员密钥）撤回周转读数，字段为 `identifier, sampled, received, origin, reason`，按 `(identifier, sampled, received, origin)` 幂等。撤回未入选冷柜读数时，复核范围只含该柜及同温区名额相关柜；撤回入选冷柜读数时保留整场范围。撤回记录在裁决 `retractions` 与 `binding.retraction_records` 中留痕。

原回执永不改写。普通回读仍按现行版本校验，换版返回 `edition_changed`；复核需要原始依据时用 `GET /api/chill/receipt?request_id=…&readback=as_issued` 读取签发时原文，响应带 `readback: "as_issued"`。
