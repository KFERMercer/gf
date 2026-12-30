# 商品属性与编辑

`item publish` 和 `item update` 的属性、预览和标题规则。

## 属性

### 属性数据从哪来

`gf category recommend` 返回 `properties`，每项含属性 ID、属性名和候选值，有 required 时一并返回。推荐值不会自动选中。

把完整命令输出，或其中的 `data`，序列化成 JSON 字符串，传给发布的 `category_json` 或更新的 `attributes_json`。

更新时以在线 editDetail 的类目为准。类目或频道 ID 不匹配，会在上传和提交前报错。

### 命令行传属性

两个命令都接受可选的 `attr` 字符串数组，写法是 `["品牌=雅浚"]` 或 `["1:2"]`。在 CLI 上重复传 `--attr`：

```bash
gf item update <商品 ID> --attr '品牌=雅浚' --attr '1:2'
```

每个属性只选一个值。名称未知或有歧义都报错。名字和数字 ID 都要从候选目录或已有标签解析出属性名和值名，解析不出来就报错，不会发送只有 ID 的标签。

### 属性的解析来源

发布从 `category_json` 的 `properties` 或原始推荐卡片解析名称。

更新默认从 editDetail 标签的 `properties` 字符串解析已有值。新值解析不出来时，把 `gf category recommend` 的输出作为 JSON 字符串传给 `--attributes-json`。

更新按属性 ID 覆盖，保留其他标签和原有扩展字段。`--clear-attrs` 先清空旧属性，再应用新选择，`-10000` 分类标签保留。发布传入属性时会先加分类标签；不传属性仍然发送空数组。

## 离线预览

两个命令都支持 `--dry-run`。它不加载登录态，不发请求，不上传图片。

发布显示拟提交的标签。更新显示标签合并项。没有提供含 `itemLabelExtList` 的详情快照时，`labels_complete` 为 `false`，最终保留项要到真实执行时才读取。

离线的名称和 ID 解析依赖上面那些 JSON 数据。清空属性的预览如果缺少详情快照，同样显示不出最终保留的分类标签。

## 标题与图片

标题最多 30 个字符，中英文都按 1 个计，且不能含 emoji。平台会把超长的标题静默截断，含 emoji 的标题直接拒绝。本地提前报错，避免标题被悄悄改短。

JPEG 上传时，装了 Pillow 就自动纠正 EXIF 方向。装法是 `pip install "gf-cli[images]"`。没装 Pillow 就原样上传，只记一条 debug 日志。

## 平台数据形状

提交的 `itemLabelExtList` 每项包含 `channelCateId`、`isUserClick`、`labelType`、`from`、`text`，以及 `properties="pid##属性名:vid##值名"`。

更新原样保留未修改的标签。更换属性值时，移除旧值的 `labelId`。
