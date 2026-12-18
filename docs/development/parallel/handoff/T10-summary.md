# T10 head taxonomy data contract handoff

日期：2026-09-28
状态：`ready-for-integration`

## Git baseline

- 任务：T10 — M3 head taxonomy production data contract。
- worktree：`.`。
- branch：`codex/t10-m3-head-taxonomy`。
- `PARALLEL_BASE_M3` tag：`parallel-base-m3-20260928`。
- base commit：`adba7cd2d60f030c215b60575369e4622acc1b8b`。
- implementation commit：`a912049`（signed schema/publisher/provider/tests）。
- review-fix commit：`c6b5016`（active boolean fail-closed、反例、schema v14 回归断言与 golden 类型修复）。

本分支仅达到 `ready-for-integration`；未声明 M3 已集成或已验收。

## Implemented contract

SQLite schema head 从 v13 升为 v14。migration 14 按以下顺序建立：

1. `catalog_head_taxonomies`：每个 Catalog revision 一条 taxonomy header；
2. `catalog_head_taxonomy_roles`：显式 `role -> category_id` 关系行；
3. 为所有已有 revision 插入 `complete=0`、无 role 行的 header。

旧 revision 的 Catalog 事实保持可读，但 taxonomy provider 返回
`head_taxonomy_incomplete`。migration 和 provider 不根据 category 名称、英文名称、
本地化文本、UI 标签或 `raw_json` 猜 role。

固定 role 集：

```text
attachment, eye_coverage, face_cover, headset,
headset_blocking, helmet, night_vision, thermal
```

完整发布必须：

- `complete` 是 JSON boolean；
- `taxonomyVersion` 是非空、已裁剪、NFKC 稳定文本；
- 每个固定 role 至少有一条映射；
- role/category 行无重复，role 已知，category 属于同一 Catalog revision；
- Catalog 的 category/slot conflict capability 均完整；
- role 行稳定排序并同时进入 Catalog content/numeric content identity；
- taxonomy SHA-256 由 `catalogRevision`、Catalog content SHA-256、taxonomy version
  和规范排序后的 role/category facts 计算，因此绑定 Catalog 内容身份。

正式 JSON 输入形状：

```json
{
  "revisionId": "catalog-2026-09-28",
  "categoryConflictsComplete": true,
  "slotConflictsComplete": true,
  "categories": [
    {"categoryId": "category-attachment"},
    {"categoryId": "category-eye"},
    {"categoryId": "category-face"},
    {"categoryId": "category-headset"},
    {"categoryId": "category-headset-blocking"},
    {"categoryId": "category-helmet"},
    {"categoryId": "category-night-vision"},
    {"categoryId": "category-thermal"}
  ],
  "items": [
    {
      "itemId": "helmet-alpha",
      "width": 2,
      "height": 2,
      "stackMaxSize": 1,
      "texts": {"en": {"name": "Helmet Alpha"}},
      "categoryIds": ["category-helmet"]
    }
  ],
  "headTaxonomy": {
    "taxonomyVersion": "head-v1",
    "complete": true,
    "roles": [
      {"role": "attachment", "categoryId": "category-attachment"},
      {"role": "eye_coverage", "categoryId": "category-eye"},
      {"role": "face_cover", "categoryId": "category-face"},
      {"role": "headset", "categoryId": "category-headset"},
      {"role": "headset_blocking", "categoryId": "category-headset-blocking"},
      {"role": "helmet", "categoryId": "category-helmet"},
      {"role": "night_vision", "categoryId": "category-night-vision"},
      {"role": "thermal", "categoryId": "category-thermal"}
    ]
  }
}
```

`complete=true` 必须提供全部八个 role，且 Catalog 仍必须满足其他既有 M2/M3
合同。省略 `headTaxonomy` 会发布一个明确的 taxonomy-incomplete revision，不会启用
head capability。

Publisher typed DTO：

```text
CatalogHeadTaxonomyDTO(
  taxonomy_version: str | None,
  complete: bool,
  roles: tuple[CatalogHeadTaxonomyRoleDTO, ...]
)

CatalogHeadTaxonomyRoleDTO(role: str, category_id: str)
```

Provider 输出是 frozen `VersionedHeadTaxonomy`，包含：

```text
context_identity
catalog_revision
catalog_content_sha256
taxonomy_version
taxonomy_content_sha256
taxonomy: HeadTaxonomy
```

Provider 只读 v14 关系表，并绑定 `ComputationContext.schema_version`、
`catalog_revision` 与 `context.identity`。默认要求 revision active；调用方显式允许读取
非 active revision 时仍无条件验证数据库 active 值是合法布尔值。schema、能力、
完整性、role、category、声明、Catalog binding 或 content hash 任一不一致均失败关闭。

## Owned files changed

- `projects/cli/src/tarkov_optimizer_cli/migrations.py`
- `projects/cli/src/tarkov_optimizer_cli/catalog_publisher.py`
- `projects/cli/src/tarkov_optimizer_cli/head_taxonomy_contract.py`
- `projects/cli/src/tarkov_optimizer_cli/head_taxonomy_provider.py`
- 对应 migration/database/Catalog/provider tests；两处受 schema v14 直接影响的
  CLI/Economy evidence 版本断言。
- 本交接记录。

未修改 `cli.py`、Loadout solver/result/application 文件、里程碑 status 或 parity。
未读取或引用 legacy 源码/测试。

## Verification evidence

从 `projects/cli/`：

```text
.venv\Scripts\ruff.exe check src tests
PASS

.venv\Scripts\ruff.exe format --check src tests
PASS: 91 files already formatted

.venv\Scripts\mypy.exe --no-incremental --strict src tests
PASS: 91 source files

.venv\Scripts\pytest.exe -q -p no:cacheprovider \
  --basetemp .test-runs\t10-full-final
821 passed in 703.70s
0 failed / 0 skipped / 0 xfailed
branch-aware coverage 95.29% (required 95%)

focused contract coverage:
79 passed
head_taxonomy_contract.py 100%
head_taxonomy_provider.py 100% branch-aware coverage
```

扩大后的 Catalog/migration/head/Loadout snapshot/M2 聚焦回归：`159 passed`。

从仓库根部：

```text
projects\cli\.venv\Scripts\python.exe docs\development\validate_design_artifacts.py
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown

projects\cli\.venv\Scripts\python.exe docs\development\validate_m3_golden.py
PASS: 9 M3 golden fixtures and manifest hashes independently recomputed
```

附加检查：

- T10 changed source/tests 对 `projects/legacy/src` 静态命中：0；
- changed source 对网络/UI/浏览器框架和常见 secret 模式命中：0；
- `git diff --check`：PASS；
- 浏览器验收：不适用，T10 是 CLI-only 数据合同且未改 UI。

当前环境没有 PATH/venv `uv`，且 `.venv\Scripts\python.exe -m uv --version`
返回 `No module named uv`；因此未运行 `uv lock --check` 或 `uv sync --frozen`，也未为此
联网安装工具。项目 runtime dependency 未改变。

## Independent review

独立只读审查对 HEAD `c6b5016bf17026937d896cd23f4e8c748453e3b4`
结论为 `APPROVE`，未发现 P0/P1/P2。审查者独立确认：

- base/tag/merge-base 正确；
- schema v14、旧 revision incomplete、规范 hash、原子发布和 relation-only provider 合同；
- stale/context/tamper/duplicate/orphan/unknown-role/invalid-boolean 全部 fail closed；
- Ruff、format、mypy、focused/full pytest 和 95% branch coverage 门禁通过；
- 没有 legacy、网络、GUI 或浏览器依赖。

## Integration instructions

T14 按 Wave 1 规定先集成 T10：

```text
git cherry-pick a912049
git cherry-pick c6b5016
git cherry-pick <T10 handoff commit>
```

集成注意事项：

1. T10 独占并注册 schema v14；不要重新编号、拆分或重复创建 taxonomy tables。
2. 后续 Catalog fixture 若要启用 `loadout head`，必须提供完整显式 `headTaxonomy`；
   仅添加名称类似 `helmet` 的 category 不会启用能力。
3. T20 应从 provider 返回的 frozen `HeadTaxonomy` 消费角色集合，不得读取
   `catalog_categories.raw_json` 或实现名称猜测 fallback。
4. T20 构造 `ComputationContext` 时必须使用当前 schema v14 和目标 Catalog revision；
   默认保持 `require_active=True`。
5. 若 T11～T13 引入新的 migration 假设，由 T14 在 T10 之后集成并重新跑 v1/v13→head
   升级、全量 pytest 与 branch coverage；不得改写 T10 功能分支历史。

## Known limitations

- T10 不注册 CLI handler，也不实现 `loadout head` application service；这是 T20/T23 范围。
- 已迁移旧 revision 与省略 `headTaxonomy` 的新 revision 都明确不可供 head use case 使用；
  需要重新发布带完整签署 taxonomy 的新 Catalog revision。
- 本分支没有实际外部 provider/network refresh；输入仍是用户显式提供的签署 Catalog JSON。
