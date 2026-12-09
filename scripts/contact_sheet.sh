#!/usr/bin/env bash
#
# Compose a labelled contact sheet from rendered previews.
#
# Tiles are labelled with an explicit strip spliced under each image rather than
# montage's own labels, which clip the font descent at small point sizes. The
# title is a wrapping caption banner across the full sheet width.
#
# montage writes a fresh PNG, which drops the embedded ICC profile, so the sheet
# is retagged with the macOS Display P3 profile afterwards. Two assumptions are
# checked rather than trusted: the result really is P3-tagged, and ImageMagick's
# PNG round-trip did not alter pixel values (a 1x1 montage is compared against
# its source).
#
# Usage:
#   contact_sheet.sh --out sheet.png --items items.tsv [--title "..."] [--columns 4]
#
# items.tsv holds one "<label><TAB><image path>" pair per line.

set -euo pipefail

# Defaults for the output profile, styling, layout, and label strip geometry.
P3_PROFILE="/System/Library/ColorSync/Profiles/Display P3.icc"
OUT=""
ITEMS=""
TITLE=""
COLUMNS=4
GAP=6
POINTSIZE=16
LABEL_HEIGHT=34
LABEL_PAD=10
BACKGROUND="#101014"
FILL="#e9e9f0"

# Print the command synopsis and exit with a usage error.
usage() {
  echo "usage: contact_sheet.sh --out <sheet.png> --items <items.tsv> [--title <text>] [--columns <n>]" >&2
  exit 2
}

# ImageMagick here has no fontconfig catalogue, so a real font file is required.
resolve_font() {
  for candidate in \
    "/System/Library/Fonts/Supplemental/Arial.ttf" \
    "/System/Library/Fonts/Supplemental/Helvetica.ttf" \
    "/System/Library/Fonts/SFNS.ttf" \
    "/System/Library/Fonts/Helvetica.ttc"
  do
    if [[ -f "$candidate" ]]; then
      echo "$candidate"
      return 0
    fi
  done
  echo ""
}

# Parse the --out, --items, --title, and --columns options.
while [[ $# -gt 0 ]]; do
  case "$1" in
    --out) OUT="${2:-}"; shift 2 ;;
    --items) ITEMS="${2:-}"; shift 2 ;;
    --title) TITLE="${2:-}"; shift 2 ;;
    --columns) COLUMNS="${2:-}"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; usage ;;
  esac
done

# Validate required options, the items file, the profile, and a usable font.
[[ -n "$OUT" && -n "$ITEMS" ]] || usage
[[ -f "$ITEMS" ]] || { echo "items file not found: $ITEMS" >&2; exit 2; }
[[ -f "$P3_PROFILE" ]] || { echo "missing colour profile: $P3_PROFILE" >&2; exit 2; }

FONT="$(resolve_font)"
[[ -n "$FONT" ]] || { echo "no usable font found for labels" >&2; exit 2; }

# Create a scratch directory (cleaned up on exit) and ensure the output parent exists.
tmpdir="$(mktemp -d)"
trap 'rm -rf "$tmpdir"' EXIT
mkdir -p "$(dirname "$OUT")"

# Build one tile per items line: pad the image with a background strip and
# annotate the label into it.
tiles=()
count=0
while IFS=$'\t' read -r label path; do
  [[ -z "${path:-}" ]] && continue
  [[ -f "$path" ]] || { echo "missing preview: $path" >&2; exit 2; }
  tile="$tmpdir/tile-$(printf '%03d' "$count").png"
  magick "$path" \
    -background "$BACKGROUND" -fill "$FILL" -font "$FONT" -pointsize "$POINTSIZE" \
    -gravity south -splice "0x${LABEL_HEIGHT}" -annotate "+0+${LABEL_PAD}" "$label" \
    "$tile"
  tiles+=("$tile")
  count=$((count + 1))
done < "$ITEMS"
(( count > 0 )) || { echo "no previews listed in $ITEMS" >&2; exit 2; }

# Avoid empty cells by not requesting more columns than there are tiles.
tile_columns="$COLUMNS"
if (( count < COLUMNS )); then
  tile_columns="$count"
fi

# Arrange the tiles into a gapped grid.
magick montage "${tiles[@]}" \
  -tile "${tile_columns}x" -geometry "+${GAP}+${GAP}" \
  -background "$BACKGROUND" \
  "$tmpdir/grid.png"

# Render the title as a caption banner spanning the grid width, with padding.
width="$(magick identify -format '%w' "$tmpdir/grid.png")"
magick -background "$BACKGROUND" -fill "$FILL" -font "$FONT" -pointsize "$POINTSIZE" \
  -size "${width}x" caption:"$TITLE" \
  -bordercolor "$BACKGROUND" -border "$LABEL_PAD" \
  "$tmpdir/banner.png"

# Stack the banner above the grid to form the final sheet.
magick "$tmpdir/banner.png" "$tmpdir/grid.png" \
  -background "$BACKGROUND" -gravity center -append \
  "$tmpdir/sheet.png"

# montage drops the source profile, so reattach Display P3 for the composited grid
magick "$tmpdir/sheet.png" -profile "$P3_PROFILE" "$OUT"

# Confirm the written file really carries the Display P3 tag.
tagged="$(sips -g profile "$OUT" 2>/dev/null | awk -F': ' '/profile/ {print $2}')"
if [[ "$tagged" != "Display P3" ]]; then
  echo "contact sheet is not tagged Display P3 (got: ${tagged:-none})" >&2
  exit 1
fi

# Round-trip the first preview through a 1x1 montage to check pixels survive.
first="$(awk -F'\t' 'NF >= 2 {print $2; exit}' "$ITEMS")"
magick montage "$first" -tile 1x1 -geometry +0+0 "$tmpdir/single.png"
# Value equality only: a near-neutral frame may be written as a grayscale PNG,
# so pixel *strings* can differ ("srgb(0,0,0)" vs "gray(0)") for equal values.
difference="$(magick compare -metric AE "$first" "$tmpdir/single.png" null: 2>&1 || true)"
difference="${difference%% *}"
if [[ "$difference" != "0" ]]; then
  echo "ImageMagick altered preview pixels: ${difference} differing pixels" >&2
  exit 1
fi

# Report the finished sheet's path, dimensions, profile, and tile count.
dims="$(magick identify -format '%wx%h' "$OUT")"
echo "contact sheet: $OUT  ${dims}  Display P3  tiles=${count}"
