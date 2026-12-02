# 主页配置与维护

## 发布

GitHub 个人主页 README 必须放在与你的用户名同名的 **公开仓库 `HublotCheung/HublotCheung`** 的默认分支根目录。

将本目录完整发布到该仓库的 `main` 分支，包括隐藏目录 `.github`。不需要启用 GitHub Pages。

首次推送会触发 `Update profile` 工作流。也可以在仓库的 **Actions → Update profile → Run workflow** 手动运行。完成后访问 <https://github.com/HublotCheung>。

## 自动更新

- 每天北京时间 21:23 更新（GitHub 定时任务可能延迟）。
- 七天贡献和三十天趋势：读取 GitHub 公开贡献日历；包括提交、PR、Issue 等 GitHub 认可的贡献，不是纯提交次数。日期使用 GitHub 日历的 UTC 边界，包含尚未结束的当天。
- 语言分布：GitHub API 返回的公开、非 Fork、未归档项目的主要语言，按仓库数量计数。排除同名主页仓库和未识别语言的仓库。不是代码字节数，也不是编程时间。
- 仓库数量是当前总量，不是七天内新增数量。
- 贪吃蛇：`Platane/snk` 根据本人贡献生成，支持深浅色。首次成功生成后显示；失败时保留旧图，其余统计继续更新。
- 浏览量使用 Komarev 第三方计数，受图片缓存影响，不是独立访客数或历史总访问量。
- 工作流仅需 GitHub 自动提供的 `GITHUB_TOKEN`，无需个人访问令牌。它不会读取私有仓库内容。

如推送步骤出现权限错误，在 **Settings → Actions → General → Workflow permissions** 检查是否允许读写。组织策略或分支保护也可能限制机器人推送。

GitHub 可能在公开仓库连续 60 天没有活动时停用定时工作流；可到 Actions 页面重新启用。

## 编辑自我介绍

直接修改 `README.md` 中 `<!-- PROFILE:START -->` **之前**的部分。自动更新只替换两条 PROFILE 标记之间的内容，保留你的介绍与项目链接。

## 本地更新

需要 Python 3.10+；脚本只使用标准库：

```bash
python3 scripts/update_profile.py
```

GitHub API 未登录时有较低的访问限额。若当前网络无法访问 API，脚本会报错并保留现有内容，不会用零值覆盖真实数据。CI 使用自动令牌访问 API。

## 后续扩展

如果希望像参考主页一样展示“某种语言写了几小时”，需先使用 WakaTime 或兼容服务采集个人数据，再单独接入；当前版本没有虚构编程时长或代码行数。

## 内容依据

自我介绍与项目描述依据以下公开页面，核对日期：2026-12-02。

- <https://github.com/HublotCheung>
- <https://github.com/HublotCheung/steel-frontier>
- <https://github.com/HublotCheung/agile-sofl-toolchain>

结构参考 <https://github.com/JaredYe04>，文案和更新脚本为本主页重新编写。
