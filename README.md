# ColorfulPrint

[简体中文](README.zh-CN.md)

ColorfulPrint is a desktop photo printing app for Windows and macOS. Use an ICC profile for your printer, paper and ink to preview how a photo will print, export a soft proof, or print a batch with a different crop for each photo.

## Install and run

Install 64-bit Python 3.10 or later. From the project directory, run the commands for your platform.

**Windows (PowerShell)**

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

The app follows your system language. The **Language** selector in the lower-right corner switches between English, Japanese, Simplified Chinese, Traditional Chinese, Spanish and French.

## Make a proof or print

1. Drop JPEG, PNG, TIFF, WebP or BMP files into the queue. Select a photo to preview it and check the photos you want to export or print.
2. Load the `.icc` or `.icm` file for your printer and paper under **Printer / paper ICC**. ColorfulPrint reads each image’s embedded profile. For untagged images, choose a source profile that matches the image’s color space. The default is sRGB.
3. Switch between **Image preview** and **Soft proof** to see how the print profile affects the photo. You can change the rendering intent, enable black point compensation or simulate paper white.
4. Choose **Export proofs…** to save full-resolution PNGs with an embedded sRGB profile. Choose **Print…** to set the paper, media type and feed source, then fit or crop each photo. For color-managed printing, use the media and quality settings used to make the profile and turn off additional color correction in the driver.

## Color and printer support

- ColorfulPrint reads ICC v2 and v4 profiles. The **ICC viewer** shows profile metadata, tags, a gamut projection and a grayscale lightness curve.
- Soft proofing supports RGB and CMYK output profiles. Direct printing sends 8-bit RGB data to the printer.
- The preview uses the display profile for the current screen when available and falls back to sRGB. You can also load a display profile manually.
- Borderless printing requires a paper size, media type and paper source for which the driver reports a fully printable sheet.

## License

ColorfulPrint is released under the [MIT License](LICENSE).

The bundled `AdobeCompat-v2.icc` profile comes from [Compact ICC Profiles](https://github.com/saucecontrol/Compact-ICC-Profiles) and is distributed under [CC0 1.0](licenses/Compact-ICC-Profiles-CC0.txt).
