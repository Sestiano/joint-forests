#!/usr/bin/env bash
# Compute study areas on this computer, then the national index and database and one package per area;
# optionally write the reports with a local model and upload everything to the GitHub releases.
#
#   scripts/italia.sh [AREAS] [--texts] [--publish]
#
# AREAS: a slug, a comma-separated list, regioni, parchi or tutte (default: tutte).
# --texts    write the reports; needs an OpenAI-compatible server at [texts] url or LLM_URL,
#            with LLM_MODEL set to the name it uses for the model.
# --publish  upload packages to the releases sito-<slug> and summaries and GeoPackages to the
#            release database, as the CI does; needs gh (GitHub CLI) logged in.
# Needs Python 3.13 with requirements.txt, osmium-tool and gdal-bin (Ubuntu or WSL:
# sudo apt install osmium-tool gdal-bin). An area that fails is logged and skipped.
set -uo pipefail
cd "$(dirname "$0")/.."

areas="tutte" texts=0 publish=0
for arg in "$@"; do
  case "$arg" in
    --texts) texts=1 ;;
    --publish) publish=1 ;;
    -*) echo "Unknown option $arg"; exit 2 ;;
    *) areas="$arg" ;;
  esac
done

mkdir -p logs dist
slugs=$(python -m joint_forests --config config.toml --list --area "$areas" 2>logs/plan.log | tail -n 1 \
  | python -c "import json, sys; print(' '.join(json.load(sys.stdin)))") || { echo "See logs/plan.log"; exit 1; }
echo "Areas: $slugs"

done_ok=() failed=()
for slug in $slugs; do
  echo "== $slug ($(date +%H:%M))"
  if python -m joint_forests --config config.toml --area "$slug" > "logs/$slug.log" 2>&1; then
    done_ok+=("$slug")
  else
    failed+=("$slug"); echo "   failed: see logs/$slug.log"
  fi
done

if [ "$texts" = 1 ]; then
  for slug in "${done_ok[@]}"; do
    python -m joint_forests.texts --config config.toml --area "$slug" >> "logs/$slug.log" 2>&1 \
      || echo "   reports for $slug failed: see logs/$slug.log"
  done
fi

python -m joint_forests.national --config config.toml --database dist/joint_forests_italia.gpkg > logs/national.log 2>&1 \
  || echo "National index failed: see logs/national.log"
for slug in "${done_ok[@]}"; do
  python -m joint_forests.package --config config.toml --area "$slug" --out dist >> "logs/$slug.log" 2>&1 \
    || echo "   package for $slug failed: see logs/$slug.log"
done

if [ "$publish" = 1 ]; then
  gh release view database > /dev/null 2>&1 || gh release create database --title "Database" \
    --notes "Riepiloghi e GeoPackage di tutte le aree calcolate; joint_forests_italia.gpkg li unisce."
  for slug in "${done_ok[@]}"; do
    zip=$(ls -t dist/joint-forests-"$slug"-*.zip | head -n 1)
    cp "$zip" "dist/joint-forests-$slug.zip"
    notes="Sito scaricabile per $slug, dati del $(date -u +%Y-%m-%d), calcolato in locale. Istruzioni in LEGGIMI.txt."
    gh release view "sito-$slug" > /dev/null 2>&1 || gh release create "sito-$slug" --title "Sito: $slug" --notes "$notes"
    gh release edit "sito-$slug" --notes "$notes"
    gh release upload "sito-$slug" "dist/joint-forests-$slug.zip" --clobber
    cp "site/data/$slug/summary.json" "dist/summary_$slug.json"
    gh release upload database "dist/summary_$slug.json" "site/data/$slug/joint_forests_$slug.gpkg" --clobber
  done
  [ -f dist/joint_forests_italia.gpkg ] && gh release upload database dist/joint_forests_italia.gpkg --clobber
fi

echo "Done: ${#done_ok[@]} areas computed, ${#failed[@]} failed${failed:+ (${failed[*]})}. Packages in dist/, logs in logs/."
