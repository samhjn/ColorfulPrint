# ColorfulPrint

用于 Windows 和 macOS 的 ICC 照片打印工作台。把图像拖入队列，选定与打印机、纸张、墨水和驱动质量档位匹配的 ICC，即可比较图像预览与软打样、批量导出校样，或向系统打印机提交多页任务。

## 运行

使用 64 位 Python 3.10 或更高版本，在项目目录中执行。首次安装需要联网下载依赖，之后可以离线使用本地打印机和 ICC。

**Windows PowerShell**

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

也可以将图像路径作为启动参数，或使用安装后虚拟环境中的 `colorfulprint` 桌面入口。

首次启动会按系统首选语言显示界面，未匹配到支持的语言时使用英语。窗口右下角的「语言」可以随时切换 English、日本語、简体中文、繁體中文、Español 或 Français，立即生效并记住选择。选择「跟随系统」可恢复自动匹配。

## 从图片到打印

1. **导入图像**。支持 JPEG、PNG、TIFF、WebP 和 BMP，也可一次拖入多个文件。选择一行即可预览，复选框决定哪些图像参与导出或打印。使用「适应」查看整幅图，或用「100%」检查原始像素并拖动平移。
2. **确认源 ICC**。优先读取各图像内嵌的配置，底栏显示实际采用的来源。未标记的 RGB 图像默认使用 sRGB，也可以指定其他工作空间或载入自己的源 ICC。未标记的 CMYK 图像需要匹配的 CMYK 源配置。
3. **载入打印机 ICC**。在「打印机 / 纸张 ICC」选择 `.icc` 或 `.icm`，也可拖入工作台。可以在本次打开的配置间切换。显示器默认跟随窗口所在屏幕，也可手动载入显示器 ICC。无法读取系统显示配置时，界面会标明 sRGB 回退。
4. **检查软打样**。切换图像预览和软打样会同步刷新队列缩略图。可选择感知、相对比色、饱和度或绝对比色，启用黑点补偿，或在软打样中模拟纸白。「色调曲线」在固定的阴影、中间调和高光输入位置调整输出，应用到当前批次。ICC 查看器可以独立打开文件，查看版本、设备类别、连接空间、标签目录，以及从实际配置采样的 CIELAB 色域投影和灰阶明度曲线。
5. **保存校样或打印**。「导出校样」以原始分辨率生成嵌入 sRGB 的 PNG，可在其他支持 ICC 的查看器中查看。重复名称会自动编号。选择「打印」后可逐页取景，再按整批份数提交。

## 照片排版与无边距

1. **确定纸张和进纸来源**。在「纸张与进纸」选择纸张、纸盒或后端托盘、介质和整批纸张方向。绿色三角标记对应驱动纵向纸张的上边，可用来核对横向排版的朝向。实际哪条边先进、打印面向上或向下，应按所选纸盒的装纸图示操作。Windows 可通过「驱动属性」设置质量，macOS 使用打印队列的质量预设。请选用制作 ICC 时的介质和质量，并关闭厂商驱动中的额外调色。
2. **检查四边余量**。软件显示驱动报告的左、上、右、下硬件余量。普通模式的页边距设为 0 时，虚线贴到驱动允许的边界，浅灰区表示硬件留白。勾选「无边距打印」会请求当前尺寸的整纸输出，默认将照片裁切铺满。四边均可打印时才能提交。Windows 会尝试驱动的标准无边距设置，也可在「驱动属性」中调整。macOS 使用队列报告的对应无边距介质规格。部分照片驱动会为覆盖纸边作额外扩展，边缘的重要细节宜留出余量。[佳能 TS8300 系列无边距说明](https://ij.manual.canon/ij/webmanual/PrinterDriver/W/TS8300%20series/1.0/EN/PPG/dg-c_borderless.html)
3. **给每张照片取景**。在「逐张裁切」中用「上一张」「下一张」切换。默认读取照片的 EXIF 方向，横竖与可用区域不匹配时自动旋转 90°。可以选择自动转向的顺逆时针方向，也可对当前照片指定 0°、90°、180° 或 270°。选择「完整保留」可查看额外留白。选择「铺满并裁切」可放大至 400%，拖动纸面上的照片、移动原图取景框，或输入水平和垂直位置。预览下方会显示保留的像素范围和画面比例。
4. **复用排版**。「应用到全部照片」会复制当前照片的排版，随后可撤销，也可逐张微调。一个任务的各份副本沿用各自的裁切。在同一次运行中重新打开打印设置，会恢复上次确认的纸张设置和仍在队列中的照片排版。

## 色彩与输出

桌面界面使用 Qt 6 / PySide6，Pillow 负责图片解码，LittleCMS 2 执行 ICC v2/v4 矩阵及 LUT 转换。内置 sRGB、Adobe RGB (1998) 兼容空间、AdobeCompat v2、NTSC 1953（C 白点，γ 2.2）、Display P3、DCI-P3 和 ProPhoto RGB。可载入原厂 Adobe RGB、ClayRGB 等外部配置。[Pillow ImageCms](https://pillow.readthedocs.io/en/stable/reference/ImageCms.html) · [Qt QColorSpace](https://doc.qt.io/qtforpython-6/PySide6/QtGui/QColorSpace.html)

| 路径 | 色彩转换与交付 |
| --- | --- |
| 图像预览 | 源 ICC → 显示器 ICC |
| 软打样 | 源 ICC → 打印机模拟 → 显示器 ICC |
| 校样 PNG | 源 ICC → 打印机模拟 → sRGB，附带 sRGB ICC |
| 直接打印 | 原始分辨率图像 → 打印机 ICC 的设备 RGB → 打印队列 |

四条路径使用同一曲线设置。RGB 图像在源 RGB 空间调整曲线，其他已标记输入需要调整曲线时先转入 ProPhoto RGB。当前像素流水线为每通道 8 位，透明区域按白底合成，并应用 EXIF 方向。多帧文件读取首帧。CMYK 配置可作为源或校样设备，转换层也能生成 CMYK 像素。原生直打后端目前接收 RGB。

Windows 使用作业专属 DEVMODE 和 GDI 输出设备像素，并请求关闭系统 ICM。macOS 读取 CUPS 纸张及硬件边距，按物理纸张方向生成无损 DeviceRGB 多页 PDF，以固定方向和应用管理颜色选项提交给指定队列。实际硬拷贝的颜色取决于驱动对这些选项的支持和印刷条件。[Microsoft GDI 色彩管理](https://learn.microsoft.com/en-us/windows/win32/api/wingdi/nf-wingdi-seticmmode) · [Apple CUPS 打印选项](https://apple.github.io/cups/doc/man-lp.html)

打印前会在临时目录逐张准备设备像素，所有图像准备完成后才建立系统任务。校样导出会保留成功的文件，并列出读取或转换失败的图像。

## 验证

在虚拟环境中运行以下命令。Windows 集成测试向 Microsoft Print to PDF 虚拟队列提交临时文件。测试还会渲染 macOS 暂存 PDF，并检查 EXIF 方向、逐张取景、横向纸张、整批副本和无边距选项。

```sh
python -m pip install ".[test]"
python -m unittest discover -s tests -v
```

内置的 `AdobeCompat-v2.icc` 来自 saucecontrol 的 Compact ICC Profiles，按 CC0 提供。其 SHA-256 为 `60fb2adecacf82132db0b1c09b303316f3bbd9e2823e7ba096d01627d12d57c9`。其余工作空间由 Qt 根据色彩空间定义生成。[配置文件来源和许可](https://github.com/saucecontrol/Compact-ICC-Profiles)
