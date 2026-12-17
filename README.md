# MusixManager

独立本地音乐管理器。桌面版支持按歌曲信息自动整理文件名，没有常驻服务。

## Windows 桌面版

**[下载 Musix Manager 1.2（Windows x64）](https://github.com/panasee/MusixManager/releases/download/v1.2/Musix-Manager.exe)**。双击运行，沿用 1.0 的本地数据库。升级前请关闭旧版程序。

### 歌名、歌手和本地文件名

- 桌面「扫描文件夹」默认给新识别的音频按 **歌名 - 歌手.扩展名** 改名，可取消本次扫描的自动改名勾选。「待整理」打开和监听刷新时会自动命名新文件。新内容有标题但无歌手时只用歌名，没有标题标签时保留原文件名。已入库的同一内容优先沿用库中编辑过的名称。仅重扫不会批量更改既有文件名。
- 右键歌曲选择「编辑歌名和歌手…」，修改后点击「预览改名」再「确认保存」。编辑按歌曲身份生效，所有歌单和该歌曲在本机已索引、可用的文件副本都会更新。各文件保留原目录和扩展名。歌手可留空。
- 整理已有文件时，可多选或 Ctrl+A，再右键「按歌名 - 歌手整理文件名…」。检查新旧路径后再确认。此操作使用管理库显示的标题和歌手，缺少标题标签的曲目可能使用首次入库的文件名作为标题。
- 文件名中的 Windows 非法字符会替换为下划线，过长名称会截短，重名会加编号。原标签和音频内容保持不变，因此外部播放器仍可能显示旧标签。网盘可能同步改名，旧 M3U8 或依赖绝对路径的播放器需要重新导出或扫描。歌单撤销不恢复文件名。
- JSON / CSV 歌单导入只匹配已有歌曲。CLI 扫描和 Python 的 `Library.scan()` 默认不改名，Python 可传 `rename_new=True`。使用 `Library.name_tracks(ids, edit=("歌名", "歌手"))` 预览单曲编辑，或省略 `edit` 预览整理。传回相同参数并增加 `plan=preview["plan"]` 才执行。

### 待整理

1. 把新歌放进与 `library` 同级的 `inbox`，也可以直接放进 `library`。已扫描过 `library` 的曲库可直接点左侧「待整理」。新库先用「扫描文件夹」选择 `library`，两个文件夹请事先建好。
2. 打开栏目时会增量扫描这两个目录和子目录，停留期间会监听目录变化。也可按 F5 检查。这里只显示可用文件，包含所有 `inbox` 歌曲及尚未加入任何歌单的 `library` 歌曲。同一歌曲合并成一行，「来源 · 格式」标明文件所在位置。
3. 从「待整理」拖到左侧歌单，或右键选择「加入歌单」，可多选或新建歌单。**选中歌曲在 inbox 的文件会自动移到 library 根目录**，同名加 ` (2)` 等编号，不覆盖。已有的 `library` 文件保留原位。目标歌单已有同一首歌时只整理文件，原顺序和加入时间不变。
4. 成功后歌曲自动从栏目消失。撤销只恢复歌单关系，文件留在 `library`。从最后一个歌单移出后，歌曲会重新出现在「待整理」。该栏目不作为歌单导出。

网盘会同步文件移动。整理过程中请勿同时改动文件。若异常退出，重新进入「待整理」核对文件路径和歌单归属。

### 歌单和文件操作

- 右键左侧「我的歌单」中的歌单，选择「重命名歌单」。也可打开歌单，点击「导出」旁的「…」改名。改名保留歌曲顺序和加入时间，可撤销。
- 双击歌曲或右键选择「查看歌曲详情」，可查看当前所属的全部歌单及数量。「待整理」等动态栏目不计入歌单。
- 右键歌曲选择「打开」，由 Windows 默认播放器打开当前行的音频文件。多选时也只打开右键点击的那一首。文件有多份时，可悬停查看当前路径。暂不可用的歌曲会禁用此选项。
- 歌单默认显示「自定义排序」，沿用之前保存或导入的顺序。拖动一首或多首歌曲到绿色插入线处，松开即保存到该歌单。原加入时间不变，可撤销最近一次修改。拖到列表上下边缘可以滚动。在搜索结果中拖动时，未显示歌曲的位置不变。
- 按歌曲名称、艺术家、专辑、时长、加入时间等规则排序时，拖动只调整当前视图，排序按钮显示「临时」。搜索、F5 刷新或切到其他歌单再回来都保留临时顺序。重新选择排序、点击「取消临时排序」、切换数据库或退出程序即可清除。临时顺序不写入数据库，也不参与导出。
- 右键或点击工具栏「加入歌单」，也可以拖到左侧歌单。已有歌曲保留原顺序和加入时间，其余歌曲按当前显示顺序追加。操作后显示成功添加和已存在的数量。歌单之间按住 Shift 再松开鼠标可移动。若目标已有选中的歌曲，仍会从原歌单移出。左下角撤销可同时恢复两个歌单。
- 右键「移出歌单」只改当前歌单。右键「删除本地文件」一次只处理一个文件。同一歌曲有多份副本时先选路径，再核对确认框。会校验文件位置、状态和 SHA-256，调用系统回收站，不提供永久删除。所有歌单会保留该歌曲记录，最后一份来源被移走时显示暂不可用。
- 在「暂不可用」中，右键单选或多选歌曲，选择「清理失效记录…」可预览并永久移除曲库记录及其歌单关联。「一键清理」仅处理全库未加入任何歌单的失效记录，不受搜索条件限制。两种操作都需确认，不删除文件，不能撤销，相关的撤销记录也会清除。若磁盘暂时断开，请先重新连接并扫描。
- 网盘可能把本地删除同步到其他设备。要恢复文件，请从回收站还原后重新扫描原文件夹。歌单撤销不能恢复文件。匹配、导入歌单、列表内排序以及从其他页面加入歌单都不会移动或改写音频。

点击顶部「导出全库」，另存为新的 `.musix.json`。每次包含全库歌曲信息和全部歌单，忽略搜索过滤，按已保存的自定义排序导出。文件包含文件名、标签和哈希，不包含音频或本地路径。已有文件不会被覆盖。该文件用于手动交换，无法直接通过 MusicFree 官方备份恢复。详见 [格式说明](../docs/MUSIX_PLAYLIST_V1.md)。

首次启动默认在 `%LOCALAPPDATA%\MusixManager\library.db` 建立空的 v2 曲库，已有兼容数据库会直接打开。左下角「本地数据库」可打开另一份 v2 库或新建数据库，程序会记住切换后的路径。旧版库不会自动升级。

1. 点击「扫描文件夹」选择音乐所在目录。首次会读取全部音频，网盘占位文件可能因此下载。以后对同一根目录快速扫描，怀疑内容原位替换时选完整校验。
2. 用左侧栏目筛选音乐，Ctrl+K 搜索，F5 重新读取数据库。相同歌曲的多个路径合并展示，双击歌曲查看全部来源、哈希及可用状态。彩色缩略图是按专辑名生成的装饰图。此工具不播放音乐。
3. 选中一首或用 Ctrl / Shift 多选，点击「加入歌单」。也可以先在左侧点 + 新建歌单。自定义排序下也可用上下箭头微调位置。要把整张歌单按某个固定规则重新排列，清空搜索，选择该规则，再点「将当前规则排序保存为自定义排序…」并确认。
4. 歌单工具栏可导入单歌单 JSON / CSV。预览无冲突后才可确认替换。多歌单 QQ 导出仍需先转换。导出使用整张歌单的已保存顺序，支持 M3U8、JSON、CSV。歌单的「…」菜单可以改名或删除，均不动音频。
5. 左下角可撤销当前会话最近一次有效的歌单编辑。切库或重启会丢失界面保存的撤销 ID，不能通过界面逐步回退。大批修改前建议点击「备份」并使用新的文件名。备份包含数据库和本地路径，不复制音乐。

### 开发与构建

Python 3.12+，用 uv.lock 锁定环境。只安装核心包时不依赖 Qt。开发环境使用 `uv sync --locked --extra desktop --group bundle`，运行 `uv run --locked --extra desktop musix`。Windows 使用 `uv run --locked --extra desktop --group bundle pyinstaller --windowed --onefile --paths src Musix.pyw` 打包，可用 --icon 指定由 artwork.app_icon 生成的 ICO。dist 为本地构建目录，不跟踪到 Git。重新分发前须核对依赖许可证。下文为可选的命令行及 API 说明。

## PowerShell 快速验证

在 MusixManager 仓库根目录执行。此例创建独立临时目录并用开发依赖生成两首静音 FLAC，保留目录供检查。真实使用时将数据库放在非同步目录，选择自己的输入文件夹，不要把活跃库放进 OneDrive。

```powershell
$env:PATH = "$HOME\.local\bin;$env:PATH"
$env:UV_PROJECT_ENVIRONMENT = "$env:LOCALAPPDATA\MusixManager\venv"
uv sync --locked
$demo = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
$db = Join-Path $demo.FullName 'demo.db'
uv run python -c "import sys,soundfile as sf,numpy as np,pathlib; p=pathlib.Path(sys.argv[1]); sf.write(p/'One.flac',np.zeros(8000),8000); sf.write(p/'Two.flac',np.zeros(16000),8000)" $demo.FullName
uv run music-manager --db $db init
uv run music-manager --db $db scan $demo.FullName
$songs = uv run music-manager --db $db songs | ConvertFrom-Json
$listId = (uv run music-manager --db $db create Demo | ConvertFrom-Json).id
$inputFile = Join-Path $demo.FullName 'order.csv'
$songs | Sort-Object title -Descending | Select-Object song_id | Export-Csv -NoTypeInformation -Encoding utf8 $inputFile
$preview = uv run music-manager --db $db import $listId $inputFile --dry-run | ConvertFrom-Json
if (-not $preview.ok) { throw "预览未通过" }
$receipt = uv run music-manager --db $db import $listId $inputFile --apply --plan $preview.plan | ConvertFrom-Json
if (-not $receipt.applied) { throw "导入未完成" }
uv run music-manager --db $db show $listId --order added
uv run music-manager --db $db export $listId (Join-Path $demo.FullName 'demo.m3u8')
uv run music-manager --db $db backup (Join-Path $demo.FullName 'snapshot.db')
uv run pytest -q
```

所有命令先传 `--db PATH`，数据库扩展名限 .db、.sqlite 或 .sqlite3。只有 init 能创建数据库。查询和报告输出 UTF-8 JSON。退出码见下表。

|命令|含义|
|---|---|
|init / scan DIR [--verify] / songs|建库或迁移、递归扫描或列出来源。songs 每个路径一行，含 song_id 和 available|
|playlists / create NAME / show ID [--order manual或added或newest]|列出、创建或查看歌单。使用返回的 ID，允许重名|
|rename ID NAME / delete ID|改名或直接删除歌单及关系，删除前建议 backup|
|add ID SONG_ID ... / remove ID SONG_ID ...|追加或移除若干歌曲，支持 --ids-file，错误整批回滚|
|reorder ID SONG_ID ...|支持 --ids-file。按完整排列重排，保留加入时间|
|import ID PATH [--dry-run 或 --apply --plan TOKEN]|默认仅预览。应用会替换整单，原单中未列出的关系被移除|
|undo OPERATION_ID|撤销一张歌单的最近一次有效修改|
|export ID PATH / backup PATH|按扩展名导出 .json、.csv、.m3u8 或生成 SQLite 一致备份，均拒绝覆盖|

## Python API

```python
from pathlib import Path
from music_manager import Library


def restore_order(db: Path, folder: Path, source: Path):
    with Library(db, initialize=True) as lib:
        lib.scan(folder)
        pid = lib.create("导入")
        preview = lib.import_playlist(pid, source)
        if not preview["ok"]:
            return preview
        return lib.import_playlist(pid, source, dry_run=False, plan=preview["plan"])
```

`Library` 其余方法为 `songs()`、`playlists()`、`playlist(pid, order="manual")`、`rename(pid,name)`、`delete(pid)`、`add(pid,ids)`、`remove(pid,ids)`、`reorder(pid,ids)`、`export(pid,path)`、`backup(path)`。ids 为歌曲 ID 列表。上下文退出关闭连接，业务错误通过异常或导入报告返回，API 不依赖 Typer。

## 批量输入、预览与撤销

沿用上面的临时库，第二个示例通过 JSON 文件逆序排列，再按操作 ID 恢复。文件内容是非空字符串数组，不能混用位置参数。add、remove、reorder 均可用同一格式。完整排列必须包含所有原成员且无重复。Python 用 ID 列表，CLI 只负责解码。

```powershell
$idsFile = Join-Path $demo.FullName 'ids.json'
$ids = @($songs | Sort-Object title | ForEach-Object { $_.song_id })
ConvertTo-Json -InputObject $ids | Set-Content -Encoding utf8 $idsFile
$edit = uv run music-manager --db $db reorder $listId --ids-file $idsFile | ConvertFrom-Json
uv run music-manager --db $db undo $edit.operation_id
Get-Content -Raw $idsFile | uv run music-manager --db $db reorder $listId --ids-file -
```

- 导入默认预览，不写业务数据。先检查 `ok`、`matched`、`unmatched`、`ambiguous`、`duplicates`、`conflicts`、`would_add`、`would_remove` 和 `changed`。未解决项按从 1 开始的记录序号定位，候选提供库内 ID，不回显原始输入。仅完整通过后返回 `plan`。提交只能使用此前取得的凭证。新成员没有输入时间时采用预览时间，确保预计结果可验证。
- `plan` 绑定目标 ID、名称与有序关系摘要、输入原始字节 SHA-256 和预计结果摘要。只读检查不会预留写权限。提交重新验证目标、文件、匹配与结果；冲突后先复查新预览，不要自动重试。凭证用于本机一致性校验，没有签名或鉴权功能。文件与 SQLite 之间没有跨资源原子事务，提交时不要并发编辑输入文件。
- `delete/remove/reorder/import/add/rename` 发生实际变更时，返回 `operation_id`。在同一 SQLite 事务保存原名、原 ID、成员位置、时间和批次。每歌单仅保留最近一步，下一次有效修改替换前像。`lib.undo(receipt["operation_id"])` 或 CLI undo 检查后态摘要和操作 ID，成功后消耗前像，不能重做。删除的歌单也能原 ID 恢复。无变化时操作 ID 为 null。请保存回执。此机制不替代长期备份。
- 既有 songs、playlists 和 show 保留查询格式。修改回执含 ok、operation，歌单编辑另含 playlist_id、before_hash、after_hash、changed 和 operation_id。changed 计入新增、移除或位置及其他关系值改变的不同歌曲，改名按一次计算。Python 可捕获 `LibraryError` 并读取 `.report()`；不存在的歌曲沿用 sqlite3.IntegrityError 子类并附 errors，文件和数据库异常保留原生类型。

|CLI 退出码|结果|
|---|---|
|0|成功，stdout JSON|
|1|I/O 或数据库错误，stderr JSON，例如 io_error、already_exists、database、backup_invalid|
|2|输入或业务校验失败，stderr JSON，例如 invalid_input、unknown_field、invalid_ids、unknown_song、capacity、schema、empty_root、plan_required、invalid_plan。未解决匹配为 stdout 的 unresolved 报告|
|3|conflict，stderr JSON。reason 区分 playlist_changed、input_changed、matches_changed、undo_unavailable 等|

## 数据契约

SQLite PRAGMA user_version=2，application_id=0x4D555358。新库执行 init。v1 先关闭写入，用旧版 backup 保存独立副本，确认可读后在副本试行 `uv run music-manager --db $db init`。只有显式 init 才迁移。迁移检查旧版 DDL 和外键，在事务中增加 undo 表、写入标识及版本，失败回滚。普通打开按应用标识、版本和规范化建表及索引语句校验，拒绝未支持的自定义结构，不做全库扫描。仅本地使用，该库和备份含私有路径，不能作为公共同步包。

|表|主键与职责|
|---|---|
|songs|随机 UUID id，title、artist、album。无标题时以首次扫描文件名去扩展名代替|
|assets|全文件 SHA-256，关联 song_id，记录字节数、秒数、格式|
|sources|绝对路径，关联资源摘要、扫描根、mtime_ns、ctime_ns、可用标志。改名后旧路径保留为不可用|
|playlists|随机 UUID id、名称|
|members|playlist_id + song_id 唯一，position 从 0 开始且单内唯一，added_at 为 UTC Unix 毫秒，batch_rank 为批内序。重排保留后两者|
|undo|每个 playlist_id 一行，操作 ID、修改前 JSON、修改后摘要。删除歌单时保留|

输入为 UTF-8（可含 BOM）的 JSON 数组、带 tracks 或 musicList 的单歌单对象，或带表头 CSV。例如 `[{"title":"曲名","artist":"歌手","album":"专辑"}]`。每行使用 sha256、本库 song_id 或 title + artist 进行精确匹配。仅有标题不自动入单。同时提供的身份字段及非空 title、artist、album 必须一致，文本统一 Unicode NFKC、大小写及空白。跨库导入需要先确认本地 ID，旧 ID 不匹配时禁止自动改用摘要。辅助字段仅允许 position、path（忽略）、added_at、batch_rank（用于新关系）；单歌单外层可带 id、name。未知字段、重复 JSON 键、双列表、超过 100000 项或空列表均拒绝。追加也校验最终容量。只用最近扫描标为可用的来源，按歌曲去重。按输入行序导入，不按 position 字段重排。报告行号从 1 开始，不计表头。空清单拒绝导入。旧成员保留时间，新成员采用输入 added_at 和 batch_rank 或本次预览时刻和行序。JSON/CSV 导出含路径与关系信息，M3U8 仅含本地可读路径列表。多来源选择扫描可用路径中字典序最小者。

## 边界与验证

- 部分扩展名为 MP3 的下载文件在 ID3 标签后实际包含 Ogg 流。仅在 MPEG 解析失败且 ID3 结束位置恰好是 OggS 时，扫描器在内存中解析内部流，使用前置标签并按 ogg 登记。此路径会临时读取单个文件的音频载荷，不修改文件名或字节，也不保证播放器能按错误扩展名播放。其他解析失败仍会中止扫描。
- 多歌单 QQ 导出需要先按单个歌单提取 tracks，并将 songName、singerName、albumName 转为 title、artist、album。合并多个歌单预览时，跨歌单重复会按同一目标歌单的重复项统计。

- 同一完整文件摘要共享身份。重编码或改标签会改变摘要，当前为新歌曲，不凭标签自动合并。默认按大小和时间戳跳过，怀疑原位替换时用 `scan DIR --verify`。扫描根不可重叠，跳过子目录符号链接和 Windows junction。读取错误中止该轮，缺失路径只标记，不删除歌曲。
- 使用 Mutagen 直接读取，避免额外维护 beets 库。自动测试覆盖 FLAC 和 MP3。其余候选扩展见 catalog.py 的 AUDIO，未逐一验证。没有专用 QQ 音乐嵌套格式转换、模糊匹配、指纹或多设备同步。
- 快速模式可能漏掉同大小且时间戳不变的替换。完整校验只重读摘要，不保证感知扫描时保持所有属性不变的并发写入。扫描中遇错误、可检测的内容或目录变化会整轮中止。新空根允许扫描；有可用记录的根突然无音频时报告 empty_root 并保留旧状态。链接根拒绝，子链接跳过并计数。无法可靠区分所有静默离线子树和真实移除，部分缺失只能标记不可用。
- 备份在目标目录生成临时库，执行 SQLite Backup API、integrity_check 和 foreign_key_check，关闭后无覆盖发布。Windows 使用 rename，其他平台需要支持硬链接的文件系统。强制终止可能留下临时文件。恢复时用另一条 --db 路径打开备份副本。
