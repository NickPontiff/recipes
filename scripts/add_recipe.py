#!/usr/bin/env python3
"""Add or update a recipe on the static recipe site.

Reads a recipe JSON payload from a file path (or stdin when the path is "-" or
omitted), validates it, writes a standalone static page to
``recipes/<slug>.html`` with schema.org/Recipe JSON-LD, and upserts the entry
in ``recipes.json`` (sorted newest first).

Standard library only.

Usage:
    python3 scripts/add_recipe.py recipe.json
    cat recipe.json | python3 scripts/add_recipe.py
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SITE_URL = "https://nickpontiff.github.io/recipes/"
REPO_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FIELDS = ("title", "description", "ingredients", "instructions")

ISO_DURATION_RE = re.compile(
    r"^P(?!$)(?:(\d+)D)?(?:T(?=\d)(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$"
)
HUMAN_DURATION_RE = re.compile(
    r"^\s*(?:(\d+)\s*(?:h|hr|hrs|hour|hours))?\s*(?:(\d+)\s*(?:m|min|mins|minute|minutes))?\s*$",
    re.IGNORECASE,
)
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class RecipeError(ValueError):
    """Raised when a recipe payload is invalid."""


# --------------------------------------------------------------------------- #
# Normalization helpers
# --------------------------------------------------------------------------- #


def slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")
    return slug[:80].rstrip("-")


def parse_duration(value: Any, field: str) -> int | None:
    """Return a duration in whole minutes.

    Accepts an integer number of minutes, an ISO 8601 duration ("PT1H15M"),
    or a short human string ("1 hr 15 min", "45 min", "90").
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise RecipeError(f"'{field}' must be minutes or an ISO 8601 duration")
    if isinstance(value, (int, float)):
        if value < 0:
            raise RecipeError(f"'{field}' must not be negative")
        return int(round(value))
    if not isinstance(value, str):
        raise RecipeError(f"'{field}' must be minutes or an ISO 8601 duration")

    text = value.strip()
    if text.isdigit():
        return int(text)

    iso = ISO_DURATION_RE.match(text.upper())
    if iso:
        days, hours, minutes, seconds = (int(g) if g else 0 for g in iso.groups())
        return days * 1440 + hours * 60 + minutes + round(seconds / 60)

    human = HUMAN_DURATION_RE.match(text)
    if human and any(human.groups()):
        hours, minutes = (int(g) if g else 0 for g in human.groups())
        return hours * 60 + minutes

    raise RecipeError(
        f"'{field}' value {value!r} is not minutes, an ISO 8601 duration, or like '1 hr 15 min'"
    )


def iso_duration(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"PT{hours}H{mins}M"
    if hours:
        return f"PT{hours}H"
    return f"PT{mins}M"


def human_duration(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"{hours} hr {mins} min"
    if hours:
        return f"{hours} hr"
    return f"{mins} min"


def _string_list(value: Any, field: str, *, required: bool = False) -> list[str]:
    if value is None:
        if required:
            raise RecipeError(f"'{field}' is required")
        return []
    if isinstance(value, str):
        value = [part for part in re.split(r"[,\n]", value)]
    if not isinstance(value, list):
        raise RecipeError(f"'{field}' must be a list of strings")
    items = []
    for item in value:
        if not isinstance(item, str):
            raise RecipeError(f"'{field}' must contain only strings")
        item = item.strip()
        if item:
            items.append(item)
    if required and not items:
        raise RecipeError(f"'{field}' must contain at least one item")
    return items


def _instructions(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list) or not value:
        raise RecipeError("'instructions' must be a non-empty list")
    steps = []
    for index, item in enumerate(value, start=1):
        if isinstance(item, str):
            step = {"text": item.strip()}
        elif isinstance(item, dict):
            text = item.get("text")
            if not isinstance(text, str):
                raise RecipeError(f"instruction {index} must have a 'text' string")
            step = {"text": text.strip()}
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                step["name"] = name.strip()
        else:
            raise RecipeError(f"instruction {index} must be a string or an object with 'text'")
        if not step["text"]:
            raise RecipeError(f"instruction {index} is empty")
        steps.append(step)
    return steps


def _optional_str(data: dict[str, Any], field: str) -> str:
    value = data.get(field)
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and field == "servings":
        return str(value)
    if not isinstance(value, str):
        raise RecipeError(f"'{field}' must be a string")
    return value.strip()


def _url(data: dict[str, Any], field: str) -> str:
    value = _optional_str(data, field)
    if value and not re.match(r"^https?://", value, re.IGNORECASE):
        raise RecipeError(f"'{field}' must be an http(s) URL")
    return value


def normalize_recipe(data: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """Validate a raw payload and return a normalized recipe dict."""
    if not isinstance(data, dict):
        raise RecipeError("recipe payload must be a JSON object")

    missing = [f for f in REQUIRED_FIELDS if data.get(f) in (None, "", [])]
    if missing:
        raise RecipeError(f"missing required field(s): {', '.join(missing)}")

    title = _optional_str(data, "title")
    description = _optional_str(data, "description")
    if not title:
        raise RecipeError("'title' must not be blank")
    if not description:
        raise RecipeError("'description' must not be blank")

    slug = _optional_str(data, "slug") or slugify(title)
    if not SLUG_RE.match(slug):
        raise RecipeError(f"slug {slug!r} must be lowercase letters, digits, and hyphens")

    prep = parse_duration(data.get("prepTime"), "prepTime")
    cook = parse_duration(data.get("cookTime"), "cookTime")
    total = parse_duration(data.get("totalTime"), "totalTime")
    if total is None and (prep is not None or cook is not None):
        total = (prep or 0) + (cook or 0)

    added_at = _optional_str(data, "addedAt")
    if added_at:
        try:
            datetime.fromisoformat(added_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise RecipeError("'addedAt' must be an ISO 8601 timestamp") from exc
    else:
        added_at = (now or datetime.now(timezone.utc)).replace(microsecond=0).isoformat()
        added_at = added_at.replace("+00:00", "Z")

    return {
        "slug": slug,
        "title": title,
        "description": description,
        "ingredients": _string_list(data.get("ingredients"), "ingredients", required=True),
        "instructions": _instructions(data.get("instructions")),
        "notes": _string_list(data.get("notes"), "notes"),
        "tags": _string_list(data.get("tags"), "tags"),
        "category": _optional_str(data, "category"),
        "cuisine": _optional_str(data, "cuisine"),
        "keywords": _string_list(data.get("keywords"), "keywords"),
        "servings": _optional_str(data, "servings"),
        "prepTime": prep,
        "cookTime": cook,
        "totalTime": total,
        "image": _url(data, "image"),
        "sourceUrl": _url(data, "sourceUrl"),
        "author": _optional_str(data, "author"),
        "addedAt": added_at,
    }


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def recipe_url(slug: str, site_url: str = SITE_URL) -> str:
    return f"{site_url.rstrip('/')}/recipes/{slug}.html"


def build_json_ld(recipe: dict[str, Any], site_url: str = SITE_URL) -> dict[str, Any]:
    ld: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Recipe",
        "name": recipe["title"],
        "description": recipe["description"],
        "url": recipe_url(recipe["slug"], site_url),
        "datePublished": recipe["addedAt"][:10],
        "recipeIngredient": recipe["ingredients"],
        "recipeInstructions": [
            {"@type": "HowToStep", "position": i, **step}
            for i, step in enumerate(recipe["instructions"], start=1)
        ],
        "recipeYield": recipe["servings"] or "1",
    }
    for field in ("prepTime", "cookTime", "totalTime"):
        if recipe[field] is not None:
            ld[field] = iso_duration(recipe[field])
    if recipe["category"]:
        ld["recipeCategory"] = recipe["category"]
    if recipe["cuisine"]:
        ld["recipeCuisine"] = recipe["cuisine"]
    keywords = recipe["keywords"] or recipe["tags"]
    if keywords:
        ld["keywords"] = ", ".join(keywords)
    if recipe["image"]:
        ld["image"] = [recipe["image"]]
    if recipe["author"]:
        ld["author"] = {"@type": "Person", "name": recipe["author"]}
    if recipe["sourceUrl"]:
        ld["isBasedOn"] = recipe["sourceUrl"]
    return ld


def safe_json_ld(data: dict[str, Any]) -> str:
    """Serialize JSON so it can't break out of a <script> element."""
    text = json.dumps(data, ensure_ascii=False, indent=2)
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def e(value: str) -> str:
    return html.escape(value, quote=True)


def render_page(recipe: dict[str, Any], site_url: str = SITE_URL) -> str:
    url = recipe_url(recipe["slug"], site_url)
    title = recipe["title"]
    description = recipe["description"]

    meta_items = []
    for label, field in (("Prep", "prepTime"), ("Cook", "cookTime"), ("Total", "totalTime")):
        if recipe[field] is not None:
            meta_items.append((label, human_duration(recipe[field])))
    if recipe["servings"]:
        meta_items.append(("Serves", recipe["servings"]))
    meta_bar = ""
    if meta_items:
        rows = "\n".join(
            f'          <div><dt>{e(label)}</dt><dd>{e(value)}</dd></div>'
            for label, value in meta_items
        )
        meta_bar = f'        <dl class="meta-bar">\n{rows}\n        </dl>\n'

    tags = ""
    if recipe["tags"]:
        chips = "".join(f'<li class="tag">{e(tag)}</li>' for tag in recipe["tags"])
        tags = f'        <ul class="tags" aria-label="Tags">{chips}</ul>\n'

    image = ""
    if recipe["image"]:
        image = (
            f'      <img class="hero-image" src="{e(recipe["image"])}" alt="{e(title)}" '
            'loading="eager" decoding="async">\n'
        )

    ingredients = "\n".join(
        f'          <li><label><input type="checkbox"> <span>{e(item)}</span></label></li>'
        for item in recipe["ingredients"]
    )

    steps = []
    for step in recipe["instructions"]:
        name = f'<strong class="step-name">{e(step["name"])}</strong> ' if step.get("name") else ""
        steps.append(f"          <li>{name}{e(step['text'])}</li>")
    instructions = "\n".join(steps)

    notes = ""
    if recipe["notes"]:
        items = "\n".join(f"          <li>{e(note)}</li>" for note in recipe["notes"])
        notes = (
            '      <section class="notes" aria-labelledby="notes-heading">\n'
            '        <h2 id="notes-heading">Notes &amp; tips</h2>\n'
            f"        <ul>\n{items}\n        </ul>\n"
            "      </section>\n"
        )

    attribution = ""
    if recipe["sourceUrl"]:
        who = f" by {e(recipe['author'])}" if recipe["author"] else ""
        attribution = (
            '      <p class="attribution">Adapted from the '
            f'<a href="{e(recipe["sourceUrl"])}" rel="noopener" target="_blank">original TikTok video</a>'
            f"{who}.</p>\n"
        )

    og_image = ""
    if recipe["image"]:
        og_image = f'  <meta property="og:image" content="{e(recipe["image"])}">\n'

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{e(title)} · Recipes</title>
  <meta name="description" content="{e(description)}">
  <link rel="canonical" href="{e(url)}">
  <meta property="og:type" content="article">
  <meta property="og:title" content="{e(title)}">
  <meta property="og:description" content="{e(description)}">
  <meta property="og:url" content="{e(url)}">
{og_image}  <meta name="theme-color" content="#fbf7f0">
  <link rel="stylesheet" href="../styles.css">
  <script type="application/ld+json">
{safe_json_ld(build_json_ld(recipe, site_url))}
  </script>
</head>
<body class="recipe-page">
  <header class="site-header">
    <a class="back-link" href="../index.html">&larr; All recipes</a>
  </header>
  <main class="container">
    <article class="recipe">
      <header class="recipe-header">
        <h1>{e(title)}</h1>
        <p class="lede">{e(description)}</p>
{tags}{meta_bar}      </header>
{image}      <div class="recipe-body">
        <section class="ingredients" aria-labelledby="ingredients-heading">
          <h2 id="ingredients-heading">Ingredients</h2>
          <ul class="checklist">
{ingredients}
          </ul>
        </section>
        <section class="instructions" aria-labelledby="instructions-heading">
          <h2 id="instructions-heading">Instructions</h2>
          <ol class="steps">
{instructions}
          </ol>
        </section>
      </div>
{notes}{attribution}    </article>
  </main>
  <footer class="site-footer">
    <a href="../index.html">Back to all recipes</a>
  </footer>
</body>
</html>
"""


def manifest_entry(recipe: dict[str, Any]) -> dict[str, Any]:
    def fmt(minutes: int | None) -> str | None:
        return iso_duration(minutes) if minutes is not None else None

    return {
        "slug": recipe["slug"],
        "title": recipe["title"],
        "description": recipe["description"],
        "tags": recipe["tags"],
        "ingredients": recipe["ingredients"],
        "prepTime": fmt(recipe["prepTime"]),
        "cookTime": fmt(recipe["cookTime"]),
        "totalTime": fmt(recipe["totalTime"]),
        "servings": recipe["servings"] or None,
        "image": recipe["image"] or None,
        "sourceUrl": recipe["sourceUrl"] or None,
        "addedAt": recipe["addedAt"],
        "path": f"recipes/{recipe['slug']}.html",
    }


def upsert_manifest(manifest_path: Path, entry: dict[str, Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if manifest_path.exists():
        text = manifest_path.read_text(encoding="utf-8").strip()
        if text:
            loaded = json.loads(text)
            if not isinstance(loaded, list):
                raise RecipeError(f"{manifest_path} must contain a JSON array")
            entries = loaded
    entries = [item for item in entries if item.get("slug") != entry["slug"]]
    entries.append(entry)
    entries.sort(key=lambda item: item.get("addedAt") or "", reverse=True)
    manifest_path.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return entries


def add_recipe(
    data: Any,
    root: Path = REPO_ROOT,
    site_url: str = SITE_URL,
    now: datetime | None = None,
) -> Path:
    """Validate, render, and register a recipe. Returns the written page path."""
    recipe = normalize_recipe(data, now=now)
    recipes_dir = root / "recipes"
    recipes_dir.mkdir(parents=True, exist_ok=True)
    page_path = recipes_dir / f"{recipe['slug']}.html"
    page_path.write_text(render_page(recipe, site_url), encoding="utf-8")
    upsert_manifest(root / "recipes.json", manifest_entry(recipe))
    return page_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "payload",
        nargs="?",
        default="-",
        help="path to a recipe JSON file, or '-' to read from stdin (default)",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="site root containing recipes.json and recipes/ (default: repo root)",
    )
    parser.add_argument("--site-url", default=SITE_URL, help=f"public site URL (default: {SITE_URL})")
    args = parser.parse_args(argv)

    try:
        if args.payload == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(args.payload).read_text(encoding="utf-8")
        data = json.loads(raw)
        page = add_recipe(data, root=args.root, site_url=args.site_url)
    except (OSError, json.JSONDecodeError, RecipeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    slug = page.stem
    print(f"Wrote {page}")
    print(f"Live URL: {recipe_url(slug, args.site_url)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
