# recipes

Recipes distilled from TikTok videos, published as a zero-build static site on GitHub Pages:

**https://nickpontiff.github.io/recipes/**

Every recipe is a standalone HTML page with `schema.org/Recipe` JSON-LD, so it can be imported into HomeView (or any recipe app) by URL, and it reads well on a phone or tablet in the kitchen.

## Layout

| Path | Purpose |
| --- | --- |
| `index.html` | Browsable, searchable recipe index (reads `recipes.json`). |
| `styles.css` | Shared responsive + print styles. |
| `recipes.json` | Manifest of all recipes, newest first. Starts as `[]`. |
| `recipes/<slug>.html` | Generated static recipe pages. |
| `scripts/add_recipe.py` | Generator: validates a recipe, writes its page, updates the manifest. |
| `tests/` | `unittest` suite for the generator. |
| `.nojekyll` | Tells GitHub Pages to serve files as-is. |

Pages deploys straight from `main` (`/ (root)`); there is no build step.

## Adding a recipe

Requires Python 3.10+ (standard library only).

```bash
python3 scripts/add_recipe.py path/to/recipe.json
# or
pbpaste | python3 scripts/add_recipe.py
```

This writes `recipes/<slug>.html` and inserts (or replaces) the matching entry in `recipes.json`. Commit both and push to `main` to publish. The recipe will be live at `https://nickpontiff.github.io/recipes/recipes/<slug>.html`.

### Recipe JSON

```json
{
  "title": "Crispy Smashed Potatoes",
  "description": "Golden, crunchy potatoes with garlic butter and herbs.",
  "ingredients": ["1.5 lb baby potatoes", "3 tbsp butter", "2 cloves garlic, minced"],
  "instructions": [
    "Boil the potatoes in salted water until fork tender, about 15 minutes.",
    { "name": "Smash", "text": "Smash each potato flat on an oiled sheet pan." },
    "Brush with garlic butter and roast at 450°F until crispy."
  ],
  "notes": ["Dry the potatoes well for maximum crunch."],
  "tags": ["side", "potatoes"],
  "category": "Side Dish",
  "cuisine": "American",
  "keywords": ["smashed potatoes", "garlic butter"],
  "servings": "4",
  "prepTime": 10,
  "cookTime": "PT40M",
  "totalTime": "50 min",
  "image": "https://example.com/potatoes.jpg",
  "sourceUrl": "https://www.tiktok.com/@creator/video/1234567890",
  "author": "@creator",
  "slug": "crispy-smashed-potatoes",
  "addedAt": "2027-01-01T12:00:00Z"
}
```

| Field | Required | Notes |
| --- | --- | --- |
| `title` | yes | Recipe name. |
| `description` | yes | One or two sentences. |
| `ingredients` | yes | List of strings. |
| `instructions` | yes | List of strings or `{ "name"?, "text" }` objects; become `HowToStep`s. |
| `notes` | no | Tips shown under the instructions. |
| `tags` | no | Used for index filters; also the JSON-LD `keywords` if `keywords` is absent. |
| `category`, `cuisine` | no | `recipeCategory` / `recipeCuisine`. |
| `keywords` | no | List of strings. |
| `servings` | no | `recipeYield` (defaults to `"1"`). |
| `prepTime`, `cookTime`, `totalTime` | no | Minutes (`15`), ISO 8601 (`"PT1H15M"`), or `"1 hr 15 min"`. `totalTime` defaults to prep + cook. |
| `image` | no | Absolute http(s) URL. |
| `sourceUrl` | no | Original TikTok video; linked as attribution. |
| `author` | no | Creator name/handle. |
| `slug` | no | Lowercase, hyphenated; derived from `title` when omitted. |
| `addedAt` | no | ISO 8601 timestamp; defaults to now (UTC). Controls index order. |

Re-running the script with the same slug overwrites that recipe.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests run the generator against a temporary directory, so the repository's `recipes.json` is never touched.

## Local preview

```bash
python3 -m http.server 8000
# open http://localhost:8000/
```

(`index.html` loads `recipes.json` with `fetch`, so open it through a server rather than `file://`.)
