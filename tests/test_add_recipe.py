import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import add_recipe  # noqa: E402

VOID_TAGS = {"meta", "link", "img", "input", "br", "hr"}


def sample_recipe(**overrides):
    recipe = {
        "title": "Crispy Smashed Potatoes",
        "description": "Golden, crunchy potatoes with garlic butter & herbs.",
        "ingredients": ["1.5 lb baby potatoes", "3 tbsp butter", "2 cloves garlic"],
        "instructions": [
            "Boil the potatoes until fork tender.",
            {"name": "Smash", "text": "Smash each potato flat on a sheet pan."},
            "Roast at 450°F until crispy.",
        ],
        "notes": ["Dry the potatoes well for max crunch."],
        "tags": ["side", "potatoes"],
        "category": "Side Dish",
        "cuisine": "American",
        "servings": "4",
        "prepTime": 10,
        "cookTime": "PT40M",
        "image": "https://example.com/potatoes.jpg",
        "sourceUrl": "https://www.tiktok.com/@chef/video/123",
        "author": "@chef",
        "addedAt": "2027-01-01T12:00:00Z",
    }
    recipe.update(overrides)
    return recipe


class PageParser(HTMLParser):
    """Collects JSON-LD blocks and meta tags, and checks tag balance."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.errors = []
        self.json_ld = []
        self.meta = {}
        self.links = []
        self.checkboxes = 0
        self._in_ld = False
        self._buffer = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = attrs.get("name") or attrs.get("property")
            if key:
                self.meta[key] = attrs.get("content")
        if tag == "a":
            self.links.append(attrs.get("href"))
        if tag == "input" and attrs.get("type") == "checkbox":
            self.checkboxes += 1
        if tag == "script" and attrs.get("type") == "application/ld+json":
            self._in_ld = True
            self._buffer = []
        if tag not in VOID_TAGS:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag == "script" and self._in_ld:
            self.json_ld.append("".join(self._buffer))
            self._in_ld = False
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}>, open: {self.stack}")
            return
        self.stack.pop()

    def handle_data(self, data):
        if self._in_ld:
            self._buffer.append(data)


def parse_page(path):
    parser = PageParser()
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    return parser


class AddRecipeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "recipes.json").write_text("[]\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def manifest(self):
        return json.loads((self.root / "recipes.json").read_text(encoding="utf-8"))

    def test_generates_valid_html_with_recipe_json_ld(self):
        page = add_recipe.add_recipe(sample_recipe(), root=self.root)
        self.assertEqual(page, self.root / "recipes" / "crispy-smashed-potatoes.html")

        parsed = parse_page(page)
        self.assertEqual(parsed.errors, [])
        self.assertEqual(parsed.stack, [])
        self.assertEqual(len(parsed.json_ld), 1)

        ld = json.loads(parsed.json_ld[0])
        self.assertEqual(ld["@context"], "https://schema.org")
        self.assertEqual(ld["@type"], "Recipe")
        self.assertEqual(ld["name"], "Crispy Smashed Potatoes")
        self.assertEqual(ld["description"], "Golden, crunchy potatoes with garlic butter & herbs.")
        self.assertEqual(ld["recipeIngredient"], sample_recipe()["ingredients"])
        self.assertEqual(len(ld["recipeInstructions"]), 3)
        for step in ld["recipeInstructions"]:
            self.assertEqual(step["@type"], "HowToStep")
            self.assertTrue(step["text"])
        self.assertEqual(ld["recipeInstructions"][1]["name"], "Smash")
        self.assertEqual(ld["recipeYield"], "4")
        self.assertEqual(ld["prepTime"], "PT10M")
        self.assertEqual(ld["cookTime"], "PT40M")
        self.assertEqual(ld["totalTime"], "PT50M")
        self.assertEqual(ld["recipeCategory"], "Side Dish")
        self.assertEqual(ld["recipeCuisine"], "American")
        self.assertEqual(ld["keywords"], "side, potatoes")
        self.assertEqual(ld["image"], ["https://example.com/potatoes.jpg"])
        self.assertEqual(
            ld["url"],
            "https://nickpontiff.github.io/recipes/recipes/crispy-smashed-potatoes.html",
        )

        self.assertEqual(parsed.meta["description"], ld["description"])
        self.assertEqual(parsed.meta["og:title"], "Crispy Smashed Potatoes")
        self.assertEqual(parsed.meta["og:description"], ld["description"])
        self.assertEqual(parsed.meta["og:url"], ld["url"])
        self.assertEqual(parsed.meta["og:type"], "article")

        self.assertIn("../index.html", parsed.links)
        self.assertIn("https://www.tiktok.com/@chef/video/123", parsed.links)
        self.assertEqual(parsed.checkboxes, 3)

    def test_optional_fields_are_omitted(self):
        minimal = {
            "title": "Toast",
            "description": "Bread, but better.",
            "ingredients": ["1 slice bread"],
            "instructions": ["Toast it."],
        }
        page = add_recipe.add_recipe(minimal, root=self.root)
        ld = json.loads(parse_page(page).json_ld[0])
        for key in ("prepTime", "cookTime", "totalTime", "recipeCategory",
                    "recipeCuisine", "keywords", "image"):
            self.assertNotIn(key, ld)
        self.assertEqual(ld["recipeYield"], "1")
        entry = self.manifest()[0]
        self.assertEqual(entry["path"], "recipes/toast.html")
        self.assertIsNone(entry["image"])

    def test_escapes_html_and_script_breakout(self):
        nasty = sample_recipe(
            title="Tacos </script><script>alert(1)</script>",
            slug="tacos",
            description='Say "hi" & <b>bye</b>',
            ingredients=["<img src=x onerror=alert(1)>"],
        )
        page = add_recipe.add_recipe(nasty, root=self.root)
        text = page.read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)", text)
        self.assertNotIn("<img src=x", text)
        self.assertNotIn("<b>bye</b>", text)
        self.assertEqual(text.count("</script>"), 1)

        parsed = parse_page(page)
        self.assertEqual(parsed.errors, [])
        ld = json.loads(parsed.json_ld[0])
        self.assertEqual(ld["name"], nasty["title"])
        self.assertEqual(ld["recipeIngredient"], nasty["ingredients"])
        self.assertEqual(parsed.meta["og:title"], nasty["title"])

    def test_manifest_upserts_and_sorts_newest_first(self):
        add_recipe.add_recipe(sample_recipe(title="Old", addedAt="2026-01-01T00:00:00Z"), root=self.root)
        add_recipe.add_recipe(sample_recipe(title="New", addedAt="2026-06-01T00:00:00Z"), root=self.root)
        add_recipe.add_recipe(sample_recipe(title="Mid", addedAt="2026-03-01T00:00:00Z"), root=self.root)
        self.assertEqual([r["slug"] for r in self.manifest()], ["new", "mid", "old"])

        add_recipe.add_recipe(
            sample_recipe(title="Old", description="Updated.", addedAt="2026-12-01T00:00:00Z"),
            root=self.root,
        )
        entries = self.manifest()
        self.assertEqual([r["slug"] for r in entries], ["old", "new", "mid"])
        self.assertEqual(entries[0]["description"], "Updated.")

        expected_keys = {
            "slug", "title", "description", "tags", "ingredients", "prepTime", "cookTime",
            "totalTime", "servings", "image", "sourceUrl", "addedAt", "path",
        }
        self.assertEqual(set(entries[0]), expected_keys)
        self.assertEqual(entries[0]["path"], "recipes/old.html")
        self.assertEqual(entries[0]["totalTime"], "PT50M")

    def test_added_at_defaults_to_now(self):
        now = datetime(2027, 1, 1, 9, 30, tzinfo=timezone.utc)
        payload = sample_recipe()
        del payload["addedAt"]
        add_recipe.add_recipe(payload, root=self.root, now=now)
        self.assertEqual(self.manifest()[0]["addedAt"], "2027-01-01T09:30:00Z")

    def test_validation_errors(self):
        cases = [
            ({k: v for k, v in sample_recipe().items() if k != "title"}, "title"),
            (sample_recipe(ingredients=[]), "ingredients"),
            (sample_recipe(instructions=[]), "instructions"),
            (sample_recipe(instructions=[{"name": "x"}]), "text"),
            (sample_recipe(prepTime="a while"), "prepTime"),
            (sample_recipe(slug="Bad Slug!"), "slug"),
            (sample_recipe(sourceUrl="javascript:alert(1)"), "sourceUrl"),
            ("not an object", "JSON object"),
        ]
        for payload, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(add_recipe.RecipeError, message):
                    add_recipe.add_recipe(payload, root=self.root)
        self.assertEqual(self.manifest(), [])
        self.assertFalse((self.root / "recipes").exists())

    def test_duration_parsing(self):
        self.assertEqual(add_recipe.parse_duration("PT1H15M", "t"), 75)
        self.assertEqual(add_recipe.parse_duration("1 hr 5 min", "t"), 65)
        self.assertEqual(add_recipe.parse_duration("45 min", "t"), 45)
        self.assertEqual(add_recipe.parse_duration("90", "t"), 90)
        self.assertEqual(add_recipe.iso_duration(75), "PT1H15M")
        self.assertEqual(add_recipe.iso_duration(120), "PT2H")
        self.assertEqual(add_recipe.human_duration(75), "1 hr 15 min")

    def test_cli_reads_file_and_stdin(self):
        payload_path = self.root / "payload.json"
        payload_path.write_text(json.dumps(sample_recipe()), encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            code = add_recipe.main([str(payload_path), "--root", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn("crispy-smashed-potatoes.html", out.getvalue())

        stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps(sample_recipe(title="Stdin Soup")))
        try:
            with redirect_stdout(io.StringIO()):
                code = add_recipe.main(["--root", str(self.root)])
        finally:
            sys.stdin = stdin
        self.assertEqual(code, 0)
        self.assertTrue((self.root / "recipes" / "stdin-soup.html").exists())

        err = io.StringIO()
        sys.stdin = io.StringIO("{not json")
        try:
            with redirect_stderr(err):
                code = add_recipe.main(["--root", str(self.root)])
        finally:
            sys.stdin = stdin
        self.assertEqual(code, 1)
        self.assertIn("error:", err.getvalue())


class RepoStateTests(unittest.TestCase):
    def test_repo_manifest_is_a_json_array(self):
        data = json.loads((REPO_ROOT / "recipes.json").read_text(encoding="utf-8"))
        self.assertIsInstance(data, list)


if __name__ == "__main__":
    unittest.main()
