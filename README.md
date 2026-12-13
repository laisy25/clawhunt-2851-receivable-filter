# S2-CRM-032 · 回款计划列表接口（逾期天数 / 本月应收 / 开票状态汇总）

会员空间平台 CRM 的**只读列表接口**：`GET /api/crm/payment-plans`。
服务财务对账与催收：按到期月份、逾期天数、开票状态、企业/合同、金额区间筛期次，
返回当前筛选口径下的应收/实收/未收三个合计与状态计数。

* Python 3.11+（实测 3.14.0）· FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16（实测 16.9）
* 金额一律**整数分**（BIGINT），无浮点、无 `Numeric`
* 所有查询自动带 `org_id` 条件；排除软删除行与已被合并的企业
* 依赖 S2-IAM（身份与数据范围），未合入前用请求头接口桩，替换点集中在一处（见 §8）

---

## 1. 五分钟跑起来

```bash
# 1) 指向一个 PostgreSQL 16（示例为本机开发库；pg_trgm 由迁移自动创建）
export DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:55503/crm_payment_plans"

# 2) 建表（只走迁移，不用 create_all）
python -m pip install -r requirements.txt
python -m alembic upgrade head

# 3) 灌一套虚构演示数据
python scripts/seed_demo.py

# 4) 起服务
export CRM_PAYMENT_TODAY=2026-04-30     # 可选：把"今天"钉住，逾期天数才可复现
python -m uvicorn app.main:app --host 127.0.0.1 --port 8011

# 5) 看一眼
curl -s -H "X-User-Id: 9f2b6c1e-0000-4000-8000-0000000000c1" \
     -H "X-Org-Id: 9f2b6c1e-0000-4000-8000-000000000001" \
     "http://127.0.0.1:8011/api/crm/payment-plans?due_month=2026-02&sort=-overdue_days"
```

Windows（PowerShell）等价写法：

```powershell
$env:DATABASE_URL = "postgresql+psycopg://postgres@127.0.0.1:55503/crm_payment_plans"
python -m alembic upgrade head
python scripts/seed_demo.py
$env:CRM_PAYMENT_TODAY = "2026-04-30"     # 可选：对账重放时钉住"今天"
$env:CRM_PAYMENT_TZ = "Asia/Shanghai"     # 可选：业务时区，默认就是 Asia/Shanghai
python -m uvicorn app.main:app --host 127.0.0.1 --port 8011
```

接口文档：`http://127.0.0.1:8011/docs`（OpenAPI 自动生成，参数说明与本文一致）。

### 跑测试

```bash
python scripts/run_tests.py     # 结果同时写入 evidence/tests.txt
python -m pytest                # 直接跑也行；不加 -q 便于看逐条结果
```

`run_tests.py` / 测试本身会**自己建随机临时库**、跑 `alembic upgrade head` 建表、
跑完 `DROP`：不污染第 1 步那个库，也不在机器上留痕。
只想复跑一条：

```bash
python -m pytest tests/test_filters.py -k due_month
python -m pytest tests/test_summary.py -k acceptance
```

---

## 2. 接口

```
GET /api/crm/payment-plans
```

请求头（S2-IAM 接口桩，见 §8）：

| 头 | 必填 | 说明 |
| --- | --- | --- |
| `X-User-Id` | 是 | 调用方用户 UUID，缺失或非法 → 403 |
| `X-Org-Id` | 是 | 组织（租户）UUID；**所有查询强制按它过滤**，缺失 → 403 |
| `X-Site-Id` | 否 | 站点 UUID；带上则再按站点收窄（IAM 数据范围维度之一） |
| `X-Permissions` | 否 | 逗号分隔权限码；本单只读，权限由网关按 `crm.payment_plan.read` 放行 |

### 2.1 查询参数

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `status` | string，可多值 | 全部 | 收款状态，取值 `pending` / `partially_received` / `received` / `overdue` / `waived` / `cancelled`；重复传或逗号分隔均可 |
| `invoice_status` | string，可多值 | 全部 | 开票状态，`not_invoiced` / `invoicing` / `invoiced` / `red_flushed` |
| `company_id` | uuid | 全部 | 会员企业 id |
| `contract_id` | uuid | 全部 | 合同 id |
| `due_from` | date（YYYY-MM-DD） | 不限 | 到期日起，含当天 |
| `due_to` | date | 不限 | 到期日止，含当天；早于 `due_from` → 422 |
| `due_month` | `YYYY-MM` | 不限 | 等价于该月**首日至末日**；2 月按实际天数（闰年 29）。与 `due_from`/`due_to` 同时给时取交集 |
| `overdue_days_min` | int ≥ 0 | 不限 | 「今天减到期日 ≥ N **且未结清**」；未结清 = 实收 < 应收且状态不是 `waived`/`cancelled`。到期当天 `overdue_days=0`，但 `N=0` 仍包含它（已到期未收），`N=1` 才排除 |
| `outstanding_only` | bool | `false` | 为真时只返回应收大于实收的期次 |
| `amount_min_fen` | int，0 ≤ N ≤ 9223372036854775807 | 不限 | 应收金额下限（分，含）。列是 BIGINT，超出上限 → 422 `invalid_amount_min_fen`（不会落到库里报 500） |
| `amount_max_fen` | int，0 ≤ N ≤ 9223372036854775807 | 不限 | 应收金额上限（分，含）；小于下限 → 422 |
| `q` | string ≤ 64 | 不限 | 合同号前缀（不区分大小写）**或**企业名称模糊（pg_trgm），`%`/`_` 按字面处理；含 NUL 字符 → 422 `invalid_q` |
| `sort` | enum | `due_date` | 见 §2.3；不在白名单 → 422 |
| `page` | int ≥ 1 | 1 | 页码；上限 100000（更深的翻页请收窄筛选，游标分页属后续工单） |
| `page_size` | int | 20 | 1–100，超过 → 422 |

`due_month` 与 `due_from`/`due_to` 都只作用于 `due_date`，不改变汇总口径（汇总跟着筛选走）。

### 2.2 响应

示例即 §1 演示数据（`scripts/seed_demo.py`）在 `due_month=2026-02&sort=-overdue_days` 下的真实响应
（`items` 只列首行；原样执行 §1 的 `curl` 即可复现）：

```json
{
  "items": [
    {
      "id": "…", "contract_id": "…", "contract_no": "HT-2026-0001",
      "company_id": "…", "company_name": "杭州云启数据科技有限公司",
      "installment_no": 2, "due_date": "2026-02-28",
      "amount_due_fen": 1800000, "amount_received_fen": 0, "outstanding_fen": 1800000,
      "overdue_days": 61, "status": "pending",
      "invoice_status": "not_invoiced", "invoice_no": null
    }
  ],
  "total": 2, "page": 1, "page_size": 20,
  "summary": {
    "amount_due_total_fen": 3000000,
    "amount_received_total_fen": 1200000,
    "outstanding_total_fen": 1800000,
    "by_status": {"pending": 1, "received": 1},
    "by_invoice_status": {"invoiced": 1, "not_invoiced": 1}
  },
  "applied_filters": {"status": [], "due_month": "2026-02", "sort": "-overdue_days", "today": "2026-04-30", "…": "…"}
}
```

| 字段 | 说明 |
| --- | --- |
| `outstanding_fen` | 应收减实收；库层 `CHECK 0 ≤ 实收 ≤ 应收` 保证非负，查询不再钳位 |
| `overdue_days` | 未结清且已过到期日 → 今天减到期日；否则 0。**与 `overdue_days_min` 用同一个"今天"** |
| `status` | **库中值原样返回**，不在查询时重新派生：过期但库里是 `pending` 就返回 `pending`，逾期只体现在 `overdue_days` |
| `invoice_no` | 未开票为 `null` |
| `total` | 筛选命中的总条数，与分页无关 |
| `summary` | 筛选口径的合计与计数，**不受分页影响** |
| `applied_filters` | 实际生效的条件回显（含 `today`），对账留痕、排查"为什么少一条" |

### 2.3 排序白名单

| `sort` | 含义 | 兜底次序 |
| --- | --- | --- |
| `due_date`（默认） | 到期日升序 —— 催收先看最早的 | 合同号、期次号、id |
| `-amount_due_fen` | 应收金额降序 —— 先盯大额 | 到期日、期次号、id |
| `-overdue_days` | 逾期天数降序 | 到期日、期次号、id |
| `contract_no` | 合同号升序 | 到期日、期次号、id |

排序值只做白名单查表，永不拼进 SQL 字符串。

### 2.4 错误码

所有 4xx 与兜底 5xx 都是同一个信封，前端只认 `error.code`：

```json
{"error": {"code": "invalid_sort", "message": "sort 必须取自排序白名单",
           "field": "sort", "details": {"allowed": ["due_date", "…"]}}}
```

| HTTP | `code` | 触发 |
| --- | --- | --- |
| 403 | `unauthenticated` | 缺 `X-User-Id` 或非 UUID |
| 403 | `missing_org_scope` | 缺 `X-Org-Id`；**不会回退成"全部租户"** |
| 403 | `invalid_site_scope` | `X-Site-Id` 非 UUID |
| 422 | `invalid_status` / `invalid_invoice_status` | 枚举值不在字典内（`details.allowed` 给出全集） |
| 422 | `invalid_due_month` | 不是 `YYYY-MM`，或年份不在 2000–2100 |
| 422 | `invalid_due_range` | `due_from` 晚于 `due_to` |
| 422 | `invalid_amount_range` | `amount_min_fen` 大于 `amount_max_fen` |
| 422 | `invalid_sort` | 不在排序白名单 |
| 422 | `invalid_page` / `invalid_page_size` | 分页越界 |
| 422 | `invalid_overdue_days_min` / `invalid_amount_*_fen` | 负数或超上限（`overdue_days_min` ≤ 3650；金额 ≤ 9223372036854775807 = BIGINT 上限） |
| 422 | `invalid_q` | `q` 超过 64 字符，或含 NUL 字符（`details.forbidden = "U+0000"`） |
| 422 | `validation_error` | 框架层类型错误（如 `page=abc`、`company_id=123`），同样进信封 |
| 404 | `not_found` | 路径不存在，同样进信封 |
| 405 | `method_not_allowed` | 方法不允许（本接口只读，`POST`/`PUT` 等），同样进信封并保留 `Allow` 头 |
| 500 | `internal_error` | 未预期异常（如数据库断连）；同样进信封，堆栈只进日志 |

---

## 3. 汇总为什么一定等于逐条相加

列表、`total`、`summary` 全部从**同一个筛选子查询**出发（`app/services/payment_plans.py`）：

```
filtered = SELECT 期次字段, 应收-实收, 逾期天数 FROM items JOIN plans JOIN contracts JOIN companies
           WHERE org_id = ? AND 各类软删除/合并条件 AND <全部筛选项>
list    = SELECT * FROM filtered ORDER BY <白名单> LIMIT/OFFSET
totals  = SELECT count(*), sum(amount_due), sum(amount_received), sum(outstanding) FROM filtered
counts  = SELECT status, count(*) FROM filtered GROUP BY status        （invoice_status 同理）
```

一个 WHERE 出处 ⇒ 四个结果集必然同口径。测试 `test_acceptance_summary_totals_equal_row_sums`
逐页取回全部行再整数相加比对，同时校验三个绝对值（防止两边一起算错）。

---

## 4. 表结构与索引

四张表：`companies` / `contracts` / `payment_plans` / `payment_plan_items`，
字段取工单通用约定（`id` UUID、`org_id`、`site_id`、`created_at`、`created_by`、
`updated_at`、`deleted_at`）。期次是本接口的列表项主体；`payment_plan_items` 上冗余
`org_id`/`site_id`，跨表筛选免回表。

| 索引 | 用途 |
| --- | --- |
| `ix_payment_plan_items_org_due_status(org_id, due_date, status)` | 默认视图：租户 + 到期日 + 状态 |
| `ix_payment_plan_items_org_status` / `_org_invoice_status` | 按状态/开票状态筛与分组计数 |
| `ix_companies_name_trgm`（GIN + `gin_trgm_ops`） | `q` 的企业名称模糊 |
| `ix_contracts_contract_no_prefix`（btree `text_pattern_ops`） | `q` 的合同号前缀（`LIKE 'x%'` 才吃得到索引） |
| `uq_*` 三条**部分唯一索引**（带 `WHERE deleted_at IS NULL`） | 软删除行让出合同号/版本号/期次号 |
| `ix_payment_plans_org_company_status` / `ix_contracts_org_company` | 按企业进财务视图 |

金额约束：`amount_due_fen > 0`、`0 ≤ amount_received_fen ≤ amount_due_fen`；
状态用 `VARCHAR + CHECK`（不用原生 ENUM，增删值不必 `ALTER TYPE`，downgrade 干净）。
实际结构见 `evidence/schema.txt`。

### pg_trgm 与中文（部署前必看）

`ILIKE '%中文%'` 能否吃到 GIN 索引取决于库的 `datctype`：

* `zh-CN` / 其他能识别汉字的 UTF-8 locale：`show_trgm('云启')` 非空 → 走索引；
* `C` locale：pg_trgm 对汉字不产出 trigram，**结果是正确的**（退化为过滤），但没有索引加速。
  要兼得，初始化库时给 `--locale=zh-CN`（或 ICU locale），例如
  `initdb --encoding=UTF8 --locale=zh-CN ...`。

`evidence/query-plans.txt` 留了实测：`show_trgm` 的汉字 trigram，以及
`EXPLAIN` 里 `Bitmap Index Scan on ix_companies_name_trgm` /
`Index Scan using ix_contracts_contract_no_prefix`。

---

## 5. 时间口径

逾期天数和 `overdue_days_min` 共用依赖 `app.clock.get_today` 给出的**同一个日期**，
而不是 SQL 里各写一个 `current_date`：

* **时区**：`today` = 业务时区（`CRM_PAYMENT_TZ`，默认 `Asia/Shanghai`）的日历日。
  不是 UTC 日，也不是数据库会话时区：同一个 UTC 时刻 `2026-04-30T16:30Z` 在
  `Asia/Shanghai` 下是 05-01（逾期 62 天），在 `UTC` 下是 04-30（逾期 61 天）。
  部署到别的时区客户时只改环境变量，代码不动。
* **精度**：按**天**，不按秒。同一天 00:01 / 12:00 / 23:59 得到同一个逾期天数；
  只有跨业务时区零点才 +1 天。
* **边界**：`due_date = today` → `overdue_days = 0`（到期当天不算逾期）；
  `overdue_days_min=0` 仍包含"今天到期且未收"的期次，`=1` 才排除。
  已结清（实收 = 应收）与 `waived`/`cancelled` 状态永远不算逾期，即使已过期。
* **SQL 与 Python 一致**：库里的 `CASE` 表达式与纯函数
  `app.services.payment_plans.overdue_days_python` 逐行相等，
  `overdue_days_min=N` 的命中集合与 Python 真值集合完全相同
  （`tests/test_timezone.py`，8 档 N × 全表逐行比对）。
* 单测用 `app.dependency_overrides[get_today]` 冻在任意一天；跨时区用例覆盖
  `utc_now` 并把 `CRM_PAYMENT_TZ` 参数化；
* 运维重放历史对账单用 `CRM_PAYMENT_TODAY=2026-04-30`（显式日期，不再做时区换算）；
* 一次请求内列表、汇总、筛选不会跨零点点错一天。

---

## 6. 数据与配置来源

| 数据 / 配置 | 来源 | 说明 |
| --- | --- | --- |
| 数据库连接 | 环境变量 `DATABASE_URL` | 代码与配置文件不含任何连接串、口令 |
| 单条 SQL 超时 | `CRM_PAYMENT_STATEMENT_TIMEOUT_MS`（默认 5000） | 以 `statement_timeout` 下发，慢查询快速失败而不是拖死连接池 |
| 分页默认值/上限 | `CRM_PAYMENT_PAGE_SIZE_DEFAULT` / `_MAX`（20 / 100） | 与前端分页器一致 |
| 冻结"今天" | `CRM_PAYMENT_TODAY`（默认空 = 按业务时区取当天） | 仅对账重放用；显式日期直接生效，不做时区换算 |
| 业务时区 | `CRM_PAYMENT_TZ`（默认 `Asia/Shanghai`） | 决定"今天"是哪一天；影响 `overdue_days` 与 `overdue_days_min` 的切日 |
| 调用方身份与数据范围 | 请求头 `X-User-Id` / `X-Org-Id` / `X-Site-Id`（S2-IAM 接口桩） | 生产由网关注入，见 §8 |
| 企业/合同/计划/期次 | 库中四张表，由 S2-CRM 其他工单写入 | 本单只读，不写任何表 |
| 测试数据 | 全部虚构（企业名、合同号、金额均为编造） | 不含任何真实企业或个人信息 |

---

## 7. 生产可行性

* **只读接口 + 单事务**：四条查询共用一次连接，无写、无锁等待；`org_id` 条件走
  `(org_id, …)` 复合索引，避免全表扫。
* **多实例无状态**：服务不缓存、不落本地盘，会话与"今天"都从请求/环境来，水平扩容直接加副本。
* **兜底超时**：`statement_timeout` 到点由数据库中断，接口返回 5xx；配合网关 10s 超时，
  不会把连接池占满。慢查询先看 `application_name=crm_payment_plans` 的库内会话。
* **幂等**：GET 天然幂等；同一参数任意重试结果一致（`sort` 的兜底次序固定到 id）。
* **迁移可回滚**：`alembic downgrade base` 干净删表、再 `upgrade head` 成功；
  `alembic check` 输出 `No new upgrade operations detected.`（模型与迁移不漂移）。
  原始输出见 `evidence/alembic.txt`。
* **发布顺序**：先跑迁移（加表/索引，只增不改），再滚动发布服务；旧版本服务不认识新表也无影响。
* **失败降级**：`/healthz` 不碰库（容器探活不因库慢被判死），`/readyz` 才 `SELECT 1`。

---

## 8. 对接点（依赖 S2-IAM，可能与 S2-CRM 其他工单并行）

| 依赖 | 本单的桩 | 接入时要改的地方 |
| --- | --- | --- |
| S2-IAM 身份与数据范围 | 请求头 `X-User-Id` / `X-Org-Id` / `X-Site-Id` 解析成 `Principal` | `app/iam/authz.py::current_principal` 换成解 token；`Principal` 与 `org_id` 条件不动 |
| 读权限 `crm.payment_plan.read` | 不校验，交给网关 | 在 `current_principal` 里加一次 `principal.has(...)` 即可 |
| 企业/合同表结构 | 本单建表，字段是最小集合（`name`、`contract_no`、`company_id`、`merged_into_id`） | 主数据工单落库后按需补列，接口查询按 `id` 关联，不受影响 |
| 回款计划与期次写入 | 本单只读；`payment_plans` / `payment_plan_items` 由后续收款工单写入 | 写入方需保证「期次状态以库为准」与金额 CHECK 不被绕过 |
| 开票 | 只读 `invoice_status` / `invoice_no` | 开票工单回写这两个字段，本接口无需改动 |

---

## 9. 测试：数据矩阵与验收对照

`tests/conftest.py` 造 14 行可见数据 + 6 行应被排除的数据（软删除的期次/计划/合同/企业、
已合并企业、其他租户），默认把"今天"冻在 **2026-04-30**：

| 期次 | 到期日 | 应收(分) | 实收(分) | 状态 | 开票 | 逾期天数 | 用途 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| a | 2026-02-01 | 1,200,000 | 1,200,000 | received | invoiced | 0 | 已结清不计逾期 |
| b | 2026-02-28 | 1,800,000 | 0 | pending | not_invoiced | 61 | 2 月末日边界、逾期但状态仍 pending |
| c | 2026-01-31 | 2,400,000 | 800,000 | partially_received | invoicing | 89 | 跨年、部分收款 |
| d | 2026-03-01 | 3,000,000 | 0 | pending | not_invoiced | 60 | 大额、金额降序首位 |
| e | 2026-04-30 | 900,000 | 0 | pending | not_invoiced | 0 | 到期日 = 今天，逾期 0 |
| f | 2026-04-01 | 900,000 | 900,000 | received | invoiced | 0 | 已结清 |
| g | 2026-03-31 | 600,000 | 0 | overdue | not_invoiced | 30 | **逾期 30 天边界** |
| h | 2026-03-02 | 700,000 | 200,000 | partially_received | invoicing | 59 | 部分收款 |
| i | 2026-06-01 | 1,500,000 | 0 | pending | not_invoiced | 0 | 未来期次 |
| j | 2026-05-15 | 50,000 | 0 | pending | not_invoiced | 0 | 小额、二期 |
| k | 2026-01-15 | 450,000 | 0 | waived | not_invoiced | 0 | 减免不计逾期 |
| l | 2026-04-10 | 380,000 | 0 | cancelled | not_invoiced | 0 | 作废不计逾期 |
| m | 2026-02-10 | 250,000 | 0 | pending | not_invoiced | 79 | 2 月中间、逾期最久之一 |
| n | 2026-04-01 | 300,000 | 0 | pending | not_invoiced | 29 | **逾期 29 天，30 天筛选里必须缺席** |

合计：应收 14,430,000 / 实收 3,100,000 / 未收 11,330,000；状态计数
`pending 7 / received 2 / partially_received 2 / overdue 1 / waived 1 / cancelled 1`。

验收逐条对照：

| 验收原文 | 用例 | 断言 |
| --- | --- | --- |
| 1. `due_month=2026-02` 只返回 2026-02-01 至 2026-02-28 的期次（测试断言） | `tests/test_filters.py::test_acceptance_due_month_february_2026_bounds`、`::test_acceptance_due_month_leap_february_2028_includes_29th` | 命中集合恰为 a/b/m，日期序列 `02-01 / 02-10 / 02-28`；01-31、03-01 不在；闰年 2 月含 29 日 |
| 2. `summary` 三个合计与逐条整数相加结果相等（测试断言） | `tests/test_summary.py::test_acceptance_summary_totals_equal_row_sums`、`::test_acceptance_summary_outstanding_equals_due_minus_received` | 逐页取回 14 行整数相加 == 汇总，且等于 14,430,000 / 3,100,000 / 11,330,000 |
| 3. `overdue_days_min=30` 的边界用例通过（冻结时间测试） | `tests/test_filters.py::test_acceptance_overdue_days_min_boundary_30`、`::test_acceptance_overdue_days_min_boundary_31_excludes_30`、`tests/test_clock.py::test_overdue_filter_and_column_agree_after_clock_shift` | 30 天在、29 天不在、31 天筛掉 30 天；同一天口径下筛出行的 `overdue_days` 全 ≥ 30 |
| 4. 每个筛选参数至少 1 条用例，pytest 通过 | `tests/test_filters.py`（每个参数一条，按参数名命名）、`tests/test_errors.py`、`tests/test_units.py`、`tests/test_timezone.py` | 12 个筛选参数逐一覆盖含边界/非法值；全量 158 条通过（含 §9.2 的 4 条性质测试、§9.3 的 23 条时区/精度/边界/一致性测试，以及 `test_errors.py` 里 6 条金额 BIGINT 上限与 5xx 信封用例、2 条 `q` 含 NUL 用例、2 条 404/405 信封用例） |

### 9.1 筛选参数 → 用例 → 断言

| 参数 | 用例（`tests/test_filters.py`） | 断言要点 |
| --- | --- | --- |
| `status` | `test_filter_status_single_value`、`test_filter_status_repeated_params`、`test_filter_status_comma_separated`、`test_filter_status_ignores_duplicates`、`test_filter_status_unknown_value_is_422` | 单值 7 行；重复参数与逗号写法等价；重复值去重；非法值 422 并给出 `allowed` |
| `invoice_status` | `test_filter_invoice_status_single_and_multi`、`test_filter_invoice_status_unknown_value_is_422` | `invoicing` 2 行；多值并集 4 行；非法值 422 |
| `company_id` | `test_filter_company_id`、`test_filter_company_id_unknown_uuid_returns_empty` | 主企业 7 行；不存在的 uuid 返回空而非报错 |
| `contract_id` | `test_filter_contract_id` | 合同 ct2 命中 3 行 |
| `due_from` | `test_filter_due_from` | 下界含当天 |
| `due_to` | `test_filter_due_to` | 上界含当天 |
| `due_month` | `test_acceptance_due_month_february_2026_bounds`、`test_acceptance_due_month_leap_february_2028_includes_29th`、`test_filter_due_month_intersects_with_due_range`、`test_filter_due_month_invalid_is_422` | 月末取整月、闰年 29 日、与区间取交集、非法格式 422 |
| `overdue_days_min` | `test_acceptance_overdue_days_min_boundary_30`、`test_acceptance_overdue_days_min_boundary_31_excludes_30`、`test_filter_overdue_days_min_zero_includes_due_today`、`test_filter_overdue_days_min_one_excludes_due_today`、`test_filter_overdue_days_min_skips_settled_and_written_off`、`test_filter_overdue_days_min_negative_is_422` | 30/29/31 三档边界；0 含到期当天；已结清与减免/作废不算逾期；负数 422 |
| `outstanding_only` | `test_filter_outstanding_only`、`test_filter_outstanding_only_false_is_ignored`、`test_outstanding_only_summary_matches_rows` | 12 行且 `outstanding_fen > 0`；false 不过滤；汇总同步 |
| `amount_min_fen` | `test_filter_amount_min_fen`、`test_filter_amount_negative_is_422`、`test_amount_beyond_bigint_is_422_not_500`、`test_amount_bigint_max_boundary_is_accepted`（后两条在 `test_errors.py`） | 金额下限含边界；负数 422；超 BIGINT 上限 422 而不是 500；上限值本身可用 |
| `amount_max_fen` | `test_filter_amount_max_fen`、`test_filter_amount_range_both_ends_inclusive`、`test_filter_amount_range_reversed_is_422`、`test_amount_beyond_bigint_is_422_not_500` | 金额上限含边界；区间两端含；区间颠倒 422；超 BIGINT 上限 422 |
| `q` | `test_filter_q_contract_no_prefix`、`test_filter_q_contract_no_prefix_is_case_insensitive`、`test_filter_q_company_name_fuzzy`、`test_filter_q_company_name_fuzzy_hits_all_contracts_of_company`、`test_filter_q_escapes_like_wildcards`、`test_filter_q_blank_is_no_filter`、`test_filter_q_combines_with_status`、`test_filter_q_too_long_is_422`、`test_filter_q_no_match`、`test_q_with_nul_byte_is_422_not_500`（在 `test_errors.py`） | 合同号前缀、大小写不敏感、企业名模糊、`%`/`_` 转义、空白等于不过滤、与状态组合、超长 422、含 NUL 422 而不是 500 |

排序四个字段各有用例（`tests/test_sorting.py`）：`test_default_sort_is_due_date_ascending`、
`test_sort_by_amount_desc`、`test_sort_by_overdue_days_desc`、`test_sort_by_contract_no`、
`test_sort_stays_stable_across_pages`，相同值按期次号与 id 兜底。

### 9.2 任意输入 + 标准答案可复算（`tests/test_property.py`）

不写死"第 N 组输入对应第 M 行"，而是用固定种子的随机组合循环验证：

| 用例 | 循环 | 比对内容 |
| --- | --- | --- |
| `test_random_filter_combinations_match_reference` | 40 组随机筛选（状态、开票、区间、月份、逾期下限、未收、金额区间、q、排序任意组合） | 行集合、顺序、`outstanding_fen`、`overdue_days`、合计、两份计数 |
| `test_random_pagination_concatenation_equals_full_result` | 15 组随机 page_size（1–6） | 逐页拼接 == 单页全量 == 参考实现，无重复无跳行 |
| `test_random_scope_summary_matches_reference` | 20 组随机口径 | summary 与参考实现逐分一致，且换 page_size 不变 |
| `test_overdue_days_min_combined_with_outstanding_only` | 5 组交叉组合（逾期 30/60/0/不加 × 未收开/关） | 两条件同时开启时落在交集上，合计与参考实现一致 |

参考实现（`tests/test_property.py::_load_rows` / `_expected`）不 import `app.services`：
它用 psycopg 把四张表全量读进内存，在 Python 里按需求文字重算过滤、逾期天数、排序与合计。
两套算法独立，少一个条件、边界写成开区间、分页与汇总不同源都会在这里暴露。
种子固定（`20260430` / `20260431` / `20260432`），失败可原样复现：

```bash
python -m pytest tests/test_property.py -q
```

### 9.3 时区 / 精度 / 边界 / SQL 与 Python 一致（`tests/test_timezone.py`）

"逾期天数"最容易出错的四件事，各用参数化用例钉住：

| 用例 | 参数 | 断言 |
| --- | --- | --- |
| `test_business_today_uses_configured_timezone` | 6 组（时区 × UTC 时刻，含 `15:59Z`/`16:00Z` 跨零点两侧） | `Asia/Shanghai`、`UTC`、`Asia/Tokyo`、`America/Los_Angeles` 各自折算成正确日历日 |
| `test_api_overdue_days_follow_business_timezone` | 2 组：同一 UTC 时刻 `2026-04-30T16:30Z` × `Asia/Shanghai` / `UTC` | 接口 `applied_filters.today` 分别为 05-01 / 04-30，同一期次逾期 62 / 61 天 |
| `test_overdue_days_precision_is_whole_days` | 3 组：当天 00:01 / 12:00 / 23:59 | 逾期天数完全相同（按天，不按秒） |
| `test_due_today_is_not_overdue` | 到期日 = 今天 | `overdue_days == 0` 且该行仍在列表（未结清） |
| `test_due_today_boundary_for_overdue_days_min` | `overdue_days_min=0/1` × 到期当天 | 0 包含、1 排除（边界写成参数而不是散落在断言里） |
| `test_sql_overdue_days_matches_python_reference` | 全表 20 行（含 6 行应被排除的数据） | 库内 `CASE` 表达式结果 == `overdue_days_python(...)` 逐行相等，失配时打印差异表 |
| `test_overdue_days_min_filter_matches_python_truth_set` | 8 档 N：0/1/29/30/31/60/89/90 | 接口命中集合 == Python 真值集合；N≥1 时命中行 `overdue_days` 全 ≥ N |

复跑命令与原始输出：`python scripts/run_tests.py` → `evidence/tests.txt`（末行
`158 passed`）。逐条抽跑：

```bash
python -m pytest tests/test_filters.py -k "due_month or overdue_days_min or q_"
python -m pytest tests/test_summary.py -k acceptance
python -m pytest tests/test_clock.py
```

---

## 10. 证据文件

| 文件 | 内容 |
| --- | --- |
| `evidence/tests.txt` | 全量 pytest 原始输出（含汇总行），头部记录 Python 版本、PostgreSQL 主版本与建库方式 |
| `evidence/schema.txt` | 真实库的列、约束、索引、扩展、迁移版本 |
| `evidence/query-plans.txt` | `show_trgm` 中文 trigram + `EXPLAIN` 证明两条索引可被使用 |
| `evidence/smoke.txt` | 真实 uvicorn + 真实 PostgreSQL 下的 10 组请求与响应（含 200/403/422） |
| `evidence/alembic.txt` | 临时库里 `upgrade → downgrade base → upgrade → check → heads` 的原始输出 |

校验用摘要（sha256，评审可核对文件未被改动；`.gitattributes` 已禁用 `evidence/*.txt` 的换行转换，Windows 检出后按仓库字节计算即一致）：

| 文件 | 字节 | sha256 |
| --- | --- | --- |
| `evidence/tests.txt` | 2528 | `f796ed84d96486204d720a9b454cbc2a2bac074861ddd420ea6b4dd55a8e4931` |
| `evidence/schema.txt` | 7812 | `85b329e4be72a411dc4f4ecff9b86b54045f58fece6d938a7581ba66e78b9d8c` |
| `evidence/query-plans.txt` | 4975 | `4fa7b3401d95ef230fc70f3caf2b4c381029726dcdecdd01a1a16ea5e9a44eb3` |
| `evidence/smoke.txt` | 18729 | `3a54e4f18cc97cde3aafce9bf1bbb91cb5dc8793748ca22d08336ca60653b94b` |
| `evidence/alembic.txt` | 1836 | `124955ecb41b150a81cafcf0167218cc56dd34cbb52160330779d44e566f0d43` |

生成环境固定记录在每份证据的头部（Python 版本、PostgreSQL `server_version`、
`datctype`、建表方式、命令），换机器复跑时差异一眼可见。

复现：

```bash
python scripts/run_tests.py
python scripts/dump_schema.py
python scripts/check_indexes.py
python scripts/alembic_roundtrip.py
python -m uvicorn app.main:app --port 8011 &   # 另开终端
python scripts/smoke_http.py http://127.0.0.1:8011
```

---

## 11. 范围与不做的事

* 本单**只有这一个只读列表接口**：不含写接口、批量导入、导出、催收提醒、账单 PDF。
* 不含前端页面与小程序端（工单只要求后端接口与测试）。
* 不含游标分页、缓存层、读写分离：筛选收窄后 `page ≤ 100000` 的深翻页已足够；
  真要无限滚动，后续工单加 `(due_date, id)` 游标即可，查询结构不用推倒。
* 不含 S2-IAM 的真实鉴权实现（按工单允许用接口桩，替换点见 §8）。
* 不改动其他工单的表结构；`contracts` / `companies` 只建本接口需要的最小字段。
