# Dashboard typefaces

The LCD uses Unbounded bitmap subsets. The administration portal serves the Latin variable WOFF2 from firmware and can load it without internet access. The upstream SIL Open Font License is included beside the fonts. [Unbounded](https://fonts.google.com/specimen/Unbounded)

The C files record their glyph ranges, weights and options. For each Unbounded instance, map the digit code points to the tabular glyphs from the OpenType `tnum` feature before generating the bitmaps. [LVGL font converter 1.5.3](https://github.com/lvgl/lv_font_conv)
