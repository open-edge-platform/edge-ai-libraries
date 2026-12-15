# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Read whole lines so values with spaces (e.g. APP_UI_SUBTITLE) stay intact.
env | grep '^APP_' | while IFS= read -r i
do
  key=$(echo $i | cut -d '=' -f 1)
  value=$(echo $i | cut -d '=' -f 2-)
  echo $key=$value
  # & \ and | are special in a sed replacement
  escaped=$(printf '%s' "$value" | sed -e 's/[&\\|]/\\&/g')

  find /user/share/nginx/html -type f \( -name '*.js' -o -name '*.css' \) -exec sed -i "s|${key}|${escaped}|g" '{}' +
done