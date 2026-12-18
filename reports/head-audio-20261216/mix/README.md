# 28 件耳机的混音参数与听感

2026-12-16 · [离线对照页](耳机混音参数对照.html) · [36 字段 CSV](headset-mix.csv) · [旧版差异](spt-version-diff.csv) · [前次实测资料](../听力机制与实测.md)

**找到了 28 个具体物品 ID 的 36 项配置，共 1,008 个值。** 下文的“完整”限于所查耳机物品模板，游戏内其他混音器、音源素材、角色听力状态、空间遮挡和个人播放设备均在这张表之外。没有用客户端实测验证频响和响度，也没有取得 2026 年 12 月正式服 36 项字段的同版全量导出。

## 来源和核验范围

| 数据 | 本次核对结果 | 用法 |
|---|---|---|
| [Tarkov Changes，1.3.5.0.48914](https://pve.tarkov-changes.com/view/344) | 在页面内查找 HeadSet 或 HelmetHeadSet，可看到父模板的混音字段 | 核对字段结构，未用默认值填表 |
| [carlsmei 公开物品库](https://github.com/carlsmei/tarkovdata/blob/7a22d34f240b1bec15050d0e5a79986870a48b3b/items.json) | items.json 最后可查更新为 2026-02-19。命中 17 件，含全部 15 种参数组合 | 按 ID 取 _props。作者称来自游戏后端，属于第三方历史存档 |
| WTT-Backport [配置 1](https://github.com/WelcomeToThursday/WTT-Backport/blob/117d03475364f61fc5cb52872a7ad6eb505bd767/WTT-ContentBackport/Resources/db/CustomItems/Headphones_config_2.json) / [配置 2](https://github.com/WelcomeToThursday/WTT-Backport/blob/117d03475364f61fc5cb52872a7ad6eb505bd767/WTT-ContentBackport/Resources/db/CustomItems/update4/Headphones_config.json) / [配置 3](https://github.com/WelcomeToThursday/WTT-Backport/blob/117d03475364f61fc5cb52872a7ad6eb505bd767/WTT-ContentBackport/Resources/db/CustomItems/update9-20-26/headphones_config.json) | 2026-09 的 3 个文件分别有 2、8、3 件。与原始库重叠的 DX5 和白色 M32 共 72 项完全相同 | 从 overrideProperties 直接读取，未使用被克隆物品的值。独有的 11 件均为现有配置变体，36 项均可匹配原始库中的其他 ID |
| [本机 12 月快照](../head-audio.csv) | 28 件 × 8 项均一致，包含 1.0375 等原始精度 | 验证同名字段，余下 28 项暂不能确认在当前正式服未变 |
| [SPTushonka.Server.Assets 4.1.6](https://www.nuget.org/packages/SPTushonka.Server.Assets/4.1.6) | 15 件，只有 31 项。[该开发分支的基础游戏版本](https://github.com/SP-Tushonka/server-csharp/blob/484f3a3adb8c5e99ee8d3f59b18acce8ea964662/Libraries/SPTushonka.Server.Assets/SPT_Data/configs/core.json)为 0.16.9.40743 | 只对照差异。例如 TEP-300 的旧系数为 1.03，本机与汇总为 1.00。旧库缺少独立降水音量及四个独立压缩参数 |

[字段映射代码第 685–700 行](https://github.com/the-hideout/tarkov-data-manager/blob/bda7050e05c268bdda804998912a11c7e3f160b7/src/tarkov-data-manager/modules/get-item-properties.mjs#L685-L700)明确将 RolloffMultiplier 映射到 distanceModifier。旧 API 的 cutoffFrequency 取自 CutoffFreq，不能拿 HighpassFreq 直接回填。全部 ID 和来源网址在 CSV 中。WTT 移植配置可以印证数值一致性，不能当成独立的正式服采样。

## 代码如何影响对参数的解释

以下是 GitHub 上社区整理的旧版 SPT 客户端代码，文件提交日期为 2026-07-06。代码中的符号部分经过混淆，仅据可读调用关系分析，不能证明当前版本仍逐行相同。

- **距离。** [读取模板系数](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/EFT/NextObservedPlayer/ObservedPlayerAudioController.cs#L1805-L1810)后，[听力系数](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/EFT/NextObservedPlayer/ObservedPlayerAudioController.cs#L107-L112)取 1 与“角色听力加 1”中较大的值再乘耳机系数。[部分声音的衰减距离](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/EFT/NextObservedPlayer/ObservedPlayerAudioController.cs#L1848-L1858)还乘了环境系数。[音频片段距离判断](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/EFT/NextObservedPlayer/ObservedPlayerAudioController.cs#L1037-L1064)也用到了听力系数。此处计算的是音源距离参数，人耳能否在背景中辨认脚步还取决于最终电平。
- **分路。** [分路配置](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/%EE%AE%83.cs#L14-L48)分别传入自己、其他玩家、NPC、环境及效果返回的发送量，[混音器写入](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/%EE%AE%87.cs#L18-L35)支持渐变。按 [Unity 混音原理](https://docs.unity3d.com/2022.3/Documentation/Manual/AudioMixerInspectors.html)，发送量只影响一条路径。0 不能解释成静音，−80 也不能解释成所有效果声都没有。
- **滤波和均衡。** [滤波配置](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/%EE%AE%86.cs#L18-L46)使用高通、低通、共振和三段均衡。按 [Unity 高通](https://docs.unity3d.com/2022.3/Documentation/Manual/class-AudioHighPassFilter.html)及[参数均衡器](https://docs.unity3d.com/2022.3/Documentation/Manual/class-AudioParamEQEffect.html)解释，高通位置越高，低频一般越少。频段增益 1 表示中性，1.2 不等于 +1.2 dB。Q 控制形状，其与实际带宽的对应关系尚待验证。不能将三个中心点直接连成实测频响曲线。
- **动态。** [主压缩](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/%EE%AE%84.cs#L14-L36)和[另一组压缩配置](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/%EE%AE%85.cs#L14-L36)在这份旧代码中均读取主压缩参数。[旧模板类](https://github.com/Luna-Salamanca/assemblycsharptarkovspt4/blob/5566499af1ba6d9e85cc89c72c79ded5757cafec/%EE%BB%BD.cs)也缺少降水和独立压缩的五项新字段。新字典中有值，不足以确定这五项在当前版本如何应用。[Unity 压缩器文档](https://docs.unity3d.com/2022.3/Documentation/Manual/class-AudioCompressor.html)可解释阈值、起效、释放和增益的常规含义。

## 哪些差异最值得听

**玩家声输入相同，遮蔽声的处理不同。** 全部 28 件的其他玩家与 NPC 发送量都为 0，环境音量均为 −50，低通均为 22000。各型号的自身动作发送量从 −7 到 0，机械环境从 −15.5 到 −2，环境底声从 −10.5 到 −5。较低的自身声和环境声发送量，可能让相同的外部脚步更容易辨认。最终输出还会受到原声混入、滤波和动态压缩影响。

| 型号 | 自身 | 环境底声 | 机械环境 | 降水 | 高通 | 第二段中心 / 增益 | 可能的听感 |
|---|---:|---:|---:|---:|---:|---:|---|
| ComTac VI | −7 | −10.5 | −15.5 | −5 | 200 | 2500 / 1.2 | 自身与机械声送入量最低，中高频细节可能更突出 |
| ComTac V | −6 | −10 | −15 | −5 | 180 | 1150 / 1.2 | 相较 VI，保留更多低频的可能性较高，中频重心更低 |
| Sordin | −4.5 | −9 | −9 | −5 | 200 | 482 / 1.3 | 前两段集中于 187、482，低中频可能更厚，第一段与高通相互作用 |
| Razor | −3.5 | −7 | −9 | −5 | 250 | 1150 / 0.7 | 第二、三段均为 0.7，部分中频可能更收敛，释放值 320 为全表最长 |
| DX5 | −2 | −5 | −10 | −4 | 280 | 1600 / 0.6 | 高通最高，1600 衰减、4900 提升，可能偏薄亮 |
| TEP-300 | 0 | −5 | −2 | 0 | 260 | 3900 / 1.3 | 自身和环境声可能更显眼，整体输出又受主混音 −5 和主增益 0 影响 |

**最接近单变量的对照是 ComTac V。** 独立版和盔挂版只有第一段增益不同，中心频率 420、Q 为 1，增益分别为 1.2、1.1。若按线性振幅比解释，中心点的名义差值约为 0.76 dB，无法据此断定可辨。两种安装方式可能还受头盔影响。相比之下，6 件 ComTac VI 的 36 项全同，5 件 Liberator、4 件 Razor 和 2 件 M32 各自组内也全同。

**两种耳塞相差 26 项。** [Norvinsk 1.3.5.1 双账号测试](https://norvinsk.net/blog/tarkov-headset-hearing-distance/)中，发声者未超重时，DX5 与 TEP-300 无盔冲刺记录分别为 70 和 57 米，普通步行为 57 和 52 米。最低速蹲行都是 11 米。实际差距明显依赖声音类型，不能把距离差归因给一个参数。作者自估误差约 1–2 米。

## 哪些字段与脚步听距一起变化

沿用[前次的配对样本](../听力机制与实测.md)，对 Norvinsk 的未超重数据做 Spearman 秩相关。按型号匹配，14 个样本，不重复算颜色和盔挂版本。两种 ComTac V 在这里使用的字段全同。负号代表原始值越负时，实测距离倾向越大。

| 参数 | 与距离系数 | 冲刺 | 普通步行 | 最低速步行 | 最低速蹲行 |
|---|---:|---:|---:|---:|---:|
| 距离系数 | 1.000 | 0.975 | 0.912 | 0.798 | 0.560 |
| 自身声发送量 | −0.883 | −0.897 | −0.890 | −0.888 | −0.385 |
| 机械环境发送量 | −0.981 | −0.930 | −0.857 | −0.779 | −0.503 |
| 环境底声发送量 | −0.818 | −0.840 | −0.788 | −0.819 | −0.242 |
| 高通频率 | −0.454 | −0.470 | −0.382 | −0.479 | 0.184 |

**不能将这些相关系数直接用作评分权重。** 机械环境发送量与距离系数之间已有 −0.981 的相关性。把两项同时按排名加分，容易重复奖励同一批耳机。测试没有控制每款耳机所处的机械噪声，不能推断降低机械声本身能增加多少听距。

## 复核方法

在此目录运行 `python -B build.py`，脚本读取上级本地 CSV、原报告的页面样式、本机物品图标及已筛选的 [原始库](sources/carls.json)、[移植配置](sources/wtt.json) 和 [SPT 旧版](sources/spt416.json)。运行 `python -B verify.py` 以无头 Chrome 在断网状态核对生成页、图标、逐件数值、排序和 A/B 差异。两个脚本无须从游戏客户端获取数据。
