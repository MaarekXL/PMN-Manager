# Dashboard typefaces

These LVGL bitmap subsets use Instrument Sans for the wordmark and labels and Geist Sans for readings. The upstream SIL Open Font Licenses are included beside the subsets.

The C files record their glyph ranges, weights and options from [LVGL font converter 1.5.3](https://github.com/lvgl/lv_font_conv). Use normal width for Instrument Sans. For each Geist instance, map the digit code points to the tabular forms from the OpenType `tnum` feature before conversion. This preserves even spacing for changing digits in the bitmap fonts. [Instrument Sans](https://github.com/Instrument/instrument-sans) · [Geist](https://vercel.com/font)
