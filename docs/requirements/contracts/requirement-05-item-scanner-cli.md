# 需求5：本地图片物品识别 CLI

## Status and scope

- `legacy_status`：Not present；旧版没有此业务模块。
- `cli_status`：Implemented（M6；验收见 [`../../development/m6-acceptance.md`](../../development/m6-acceptance.md)）。
- 首版 provider：英文文字 OCR (`ocr_name`)；只读取用户显式给出的本地图片。图标识别、截图、热键、覆盖层和输入模拟均延期。
- 模块：Scanner 负责图片到候选 item id；Catalog/Economy 负责候选后的名称与价格查询。

## Command contracts

### R5-FR-001 `scan image <file>`

输入为普通文件路径、`--mode`、`--locale`、可选 `--format json`。命令必须先验证路径是单个可读文件，且解码后尺寸、像素数和格式在已公布限制内；不跟随输入目录外的间接清单。

输出包含 `method=ocr_name`、`status=accepted|ambiguous|not_found|unsupported`、OCR 语言、版本化识别资源、图片内容 hash、候选数组、分数、阈值版本和使用的 Catalog revision。只有已签署测试集阈值才允许 `accepted`；M6 阈值签署前默认最高只能返回 `ambiguous`。原始图片默认不复制、不入库、不写日志。

### R5-FR-002 candidate enrichment

识别结果只产生 item id 候选。CLI 可随后查询 Catalog 名称和当前模式 Economy 摘要，但识别分数不能因价格或名称热度改变。Economy 缺失只影响情报字段，不得把已经识别的候选改成 `not_found`。

### R5-FR-003 correction

`scan correction add` 需要图片 hash、资源版本、原候选与用户选择的 item id；item id 必须存在于指定 Catalog revision。`scan correction list` 只显示元数据。纠正记录不能直接在线改模型，也不能跨资源版本静默复用。

### R5-FR-004 diagnostics

`scan diagnostics export` 默认只导出 hash、尺寸、解码格式、阶段耗时、候选及脱敏错误；加入原图必须由另一个未来的显式高风险选项批准。导出使用原子写且不覆盖已有文件。

## Errors and boundaries

- 不可读/损坏/超限输入：验证错误，退出码 2；不产生纠正或诊断记录。
- Catalog/识别资源不可用：数据不可用，退出码 3。
- 内部识别失败：退出码 10；stderr 使用稳定错误码，不打印图片内容或绝对路径到 JSON 结果。
- 网络关闭时，只要本地 revision 完整就必须可运行；命令不会隐式刷新。

## Independent acceptance oracle

使用自建、可公开的英文物品名称文字图，不使用旧版源码、第三方项目代码或其识别资源。至少覆盖：清晰英文名、缩放、轻微旋转、模糊/低对比、两个相似文字候选、未知文字、损坏文件、资源版本变化和用户纠正隔离。预期候选集合与状态手工写入 golden fixture；中文名称仅验收 Catalog 展示，不把中文 OCR 或图标识别宣称为首版能力。
