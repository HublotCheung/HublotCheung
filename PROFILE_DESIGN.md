# 霓虹街机工作台

这次仅重设计个人主页 README 与其视觉素材、生成模板，不更改 GitHub
账号的头像、姓名、Bio、联系方式或其他 Profile 设置。

## 设计方向

- 午夜蓝底色 `#0b1020`；电光青 `#32e6ed`、霓虹粉 `#ff59bc`；
  正文与数字采用高对比的冷白色。
- 原创矢量字标、游戏手柄线稿、细网格与切角边框，体现小游戏开发兴趣。
- 保留初学者身份与原有中文介绍，不添加资历、学校、公司或地点。
- 座右铭为 **A little slow, a little fast.**
- 正文保留为 Markdown，便于搜索、复制和辅助技术读取。
  图片提供替代文字；详细统计用原生折叠区展开。
- 使用 GitHub 支持的 Markdown、HTML 和 SVG，不依赖 README 中的 JavaScript、
  外链字体或任意 CSS。主视觉保持静态，避免频闪。

## 参考与取舍

核对日期：2026-12-22。参考了以下用户的实际 README 和 SVG 源文件，
借鉴其呈现方式，没有复制头像、个人资料、代码或美术素材。

1. [georgekobaidze](https://github.com/georgekobaidze/georgekobaidze)：
   连贯的赛博朋克控制台、霓虹框线与统一统计面板。
   [作者的设计说明](https://dev.to/georgekobaidze/i-turned-my-github-profile-into-a-cyberpunk-console-with-a-city-built-from-my-contributions-h4c)。
   本版采用更简洁的独立模块，保留可阅读的正文。
2. [sm-steel](https://github.com/sm-steel/sm-steel)：
   终端式层级、霓虹信息卡，以及通过 `picture` 提供主题适配的方式。
   本版使用稳定的深色面板，在 GitHub 深浅主题中均保留霓虹视觉；
   不使用高频闪烁或依赖远端服务的打字动画。

## 自动更新

`scripts/update_profile.py` 同步生成开发概览、语言分布、贡献趋势与 README。
原有的全仓库统计、私有项目汇总、未来新项目发现逻辑保留。
仅为三个已有游戏显示已知 GitHub Pages 入口；其他新项目显示源码入口，
避免自动生成不存在的试玩地址。

统计图 URL 仍使用内容哈希更新缓存。私有仓库名称不写入 README 或图片。
原有浏览计数与贡献贪吃蛇继续保留。测试覆盖版式更新不改写简介、
新增项目、删除项目、私有信息保护、空语言数据与 SVG 有效性。

© Hublot Cheung。仅供交流学习，不涉商业；原创素材版权归作者所有，侵权必究。
