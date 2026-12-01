# Clone 与跨机器复现

公开仓库为 <https://github.com/xiaoxj372776076-cpu/CADLearn>，分支 `master`。目标是从已提交版本在新目录独立启动同一套公开网站，默认不联网、不安装 CAD 依赖、不读取 Downloads、父工作区或旧机器目录。

## 运行合同

需要 Git、Python 3.10+、Linux/macOS/WSL 和数 GiB 可用磁盘。原生 Windows 使用 WSL；浏览器需支持 WebCrypto、WebGL 和 DecompressionStream。

```bash
git clone --branch master https://github.com/xiaoxj372776076-cpu/CADLearn.git
cd CADLearn
make serve
```

打开 <http://127.0.0.1:8877/>。无 make 时依次执行 `python3 -B tools/prepare_site.py`、`python3 -B tools/check_repository.py`、`python3 -B tools/serve_cad_atlas.py serve --port 8877`。服务监听回环地址，禁止隐藏路径、符号链接、缓存与目录列表；没有 CDN、账户登录或分析服务。

原始模型、来源/许可证据、冻结程序、模板、HTML、压缩场景、缩略图和 MP4 全在仓库内。Voron 的 179,234,641 字节 STEP 由已版本化的原始 ZIP 离线恢复，并绑定 member、字节、CRC 与 SHA256；124,309,366 字节的 IKEA OBJ 完整留在其原 ZIP 中，网站不要求展开。精确例外不放过其他缺失原件，普通 Git 单文件小于 100 MiB，不需要 LFS 或源站重下载。

## 发布范围

仅公开渠道数据进入此版本。最后五个 ALE/BD case，以及更早的用户液压缸和工业样包，其原件、派生几何、图纸、媒体、截图和案例审查均排除。原机器数据不删除；通用解析器与合成测试不含对应私有模型。

使用 [发布策略](../publication/policy.json) 从本地工作快照导出新目录，**不复制旧 `.git` 历史**。公开根历史不能包含旧提交中的私域资产。导出命令不自行提交或联网：

```bash
python3 -B tools/export_public.py --destination /path/to/new/CADLearn-public
```

输出目录必须不存在。macOS 同卷可以加 `--cow` 使用独立写时复制文件，不使用会共同修改原件的硬链接。文件候选来自 Git 已跟踪与非忽略的新文件，经目录白名单、排除策略、大小和安全路径检查；公开文档由 `publication/` 覆盖。原件的公开可得性不是新的许可，仍需保留 [第三方限制](../THIRD_PARTY.md)。

## 已提交版本验证

```bash
make site-check
python3 -B tools/check_repository.py --require-git
python3 -B tools/export_public.py --audit
make clone-check
```

快照逐文件绑定长度和 SHA256，并验证离线恢复配方。`--require-git` 确认直接文件和清单在 HEAD 中携带真实字节，拒绝相关未提交更改与未拉取的 LFS 指针。

`clone-check` 真实克隆已提交 HEAD 到临时新目录，不继承虚拟环境、缓存、Git alternates 或服务状态。随后隔离运行标准库准备/核验工具，实际 GET 页面、场景、媒体、原件和冻结程序，对照哈希/MIME；检查来源轨迹、IKEA ZIP/PDF 和装配目录的闭包。较慢的全量检查不能用“首页能打开”替代。它只清理自己的临时目录和服务，不停止原 8877 网站；收据在 `.local/clone-validation.json`。

历史元数据的绝对根路径只作为来源记录，由 [snapshot-origins.json](../datasets/snapshot-origins.json) 明确映射到当前克隆，不能成为访问旧机器文件的运行依赖。

## 研究重建

看已提交网站不用此步骤。修改 CAD 解析或生成预览需 Python 3.12、锁定研究包和系统工具：

```bash
make setup
make doctor
make test
make check
make atlas
make assets-check
make assembly-videos
make assembly-check
```

`make setup` 安装 `requirements.lock` 中 44 个固定研究依赖和 editable 包到仓库自己的 `.venv`；另需 ffmpeg/ffprobe、Poppler 和 Node.js，由 doctor 检查。包安装需要网络，与离线网站启动分开。

来源轨迹、作者证据和目录全量检查只用标准库：`make assembly-sequences-check`、`make author-manuals-check`、`make assembly-catalog-check`。Node 浏览器合同测试是可选额外检查，不是快照启动前提。

源程序修改后保持输入、冻结程序和结果的哈希绑定，优先创建新实验。明确修订才用 `run --replace-freeze` 并重新评价，不把旧指标配到新代码。修改内容后先完成对应检查，再 `make snapshot-refresh`、评审、提交与 `make clone-check`。

快照复现证明文件字节一致，不承诺不同 GPU 的渲染像素相同。研究重建的时间戳、内核、字体与视频编码器可能改变输出字节，不承诺跨平台 bit-for-bit。四组曲面和六组边线表示显示方式；SPROUT 外参完整性未证实，展开动画不是配合、碰撞、工具可达或真实工艺证明。

`publication/clone-smoke.yml` 提供 Linux 自动克隆与标准库网站检查的 CI 模板，当前发布凭据不含 workflow 权限，因此没有启用远程 Actions。取得所需权限后可将模板安装到 `.github/workflows/` 并调整发布策略；是否运行成功以实际 CI 结果为准，不能把本机换目录检查说成跨平台 CAD 或制造认证。
