# ColorfulPrint

[English](README.md)

ColorfulPrint 是适用于 Windows 和 macOS 的照片打印软件。载入与打印机、纸张和墨水匹配的 ICC 配置文件，即可在屏幕上预览打印效果、导出校样，或为每张照片单独取景后批量打印。

## 安装与运行

安装 64 位 Python 3.10 或更高版本，在项目目录中执行对应平台的命令。

**Windows（PowerShell）**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m colorfulprint
```

**macOS**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m colorfulprint
```

界面默认跟随系统语言。窗口右下角的「语言」可以即时切换英语、日语、简体中文、繁体中文、西班牙语和法语。

## 从照片到打印

1. 将 JPEG、PNG、TIFF、WebP 或 BMP 文件拖入队列。选中一行即可预览，勾选需要导出或打印的照片。
2. 在「打印机 / 纸张 ICC」载入匹配的 `.icc` 或 `.icm` 文件。软件优先使用图像内嵌的 ICC。对于未标记的图像，请选择与原图色彩空间匹配的源配置，默认使用 sRGB。
3. 切换「图像预览」和「软打样」，观察打印配置对照片的影响。可以调整渲染意图、启用黑点补偿，或模拟纸白。
4. 选择「导出校样…」可保存原始分辨率、内嵌 sRGB 配置的 PNG。选择「打印…」可设置纸张、介质和进纸来源，并逐张决定完整保留还是铺满裁切。打印时请使用制作 ICC 时的介质和质量设置，并关闭驱动的额外调色。

## 色彩与打印机支持

- 支持 ICC v2 和 v4。「ICC 查看器」可查看配置文件信息、标签、色域投影和灰阶明度曲线。
- 软打样支持 RGB 和 CMYK 输出配置。直接打印向打印机发送每通道 8 位的 RGB 数据。
- 预览优先使用窗口所在屏幕的显示器配置，无法获取时使用 sRGB，也可手动载入显示器 ICC。
- 无边距打印要求驱动在所选纸张尺寸、介质和进纸来源下报告整张纸均可打印。

## 许可证

ColorfulPrint 采用 [MIT 许可证](LICENSE)。

随附的 `AdobeCompat-v2.icc` 来自 [Compact ICC Profiles](https://github.com/saucecontrol/Compact-ICC-Profiles)，沿用上游的 [CC0 1.0](licenses/Compact-ICC-Profiles-CC0.txt)。
