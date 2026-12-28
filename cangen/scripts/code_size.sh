#!/usr/bin/env bash
# Code size of pack + unpack on a Cortex-M4 (clang -Os): cangen vs. cantools.
# usage: code_size.sh CANGEN_BINARY FILE.dbc...
set -euo pipefail
cangen=$(realpath "$1"); shift
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
flags=(--target=thumbv7em-none-eabi -mcpu=cortex-m4 -mthumb -Os -ffreestanding -I"$work")
# cantools' output calls memset; bare-metal clang has no string.h of its own.
printf '#include <stddef.h>\nvoid *memset(void *, int, size_t);\n' > "$work/string.h"

# Bytes in functions named *_pack or *_unpack, and how many there are.
sum() { nm -S --radix=d "$1" | awk '$4 ~ /_(un)?pack$/ {b += $2; n++} END {print b, n}'; }

printf '%-28s %6s %10s %10s %7s\n' file funcs cangen cantools ratio
for dbc in "$@"; do
  name=$(basename "$dbc" .dbc)
  "$cangen" gen "$dbc" --skip-invalid -o "$work/ours.h" 2>/dev/null
  # `static inline` functions vanish unless used, so make them external here.
  sed 's/static inline void/void/' "$work/ours.h" > "$work/ours.c"
  clang "${flags[@]}" -c "$work/ours.c" -o "$work/ours.o"
  (cd "$work" && python3 -m cantools generate_c_source --no-strict --database-name theirs "$dbc" >/dev/null)
  # cantools checks the buffer size in every function and cangen does not, so
  # drop those checks to compare only the bit handling.
  perl -0pi -e 's/    if \(size < \d+u\) \{\n        return \(-EINVAL\);\n    \}\n//g' "$work/theirs.c"
  clang "${flags[@]}" -c "$work/theirs.c" -o "$work/theirs.o"
  read -r a n < <(sum "$work/ours.o"); read -r b m < <(sum "$work/theirs.o")
  if [ "$n" != "$m" ]; then echo "$name: $n functions vs $m, not comparable"; continue; fi
  printf '%-28s %6s %10s %10s %7s\n' "$name" "$n" "$a" "$b" "$(awk "BEGIN{printf \"%.2f\", $a/$b}")"
done
