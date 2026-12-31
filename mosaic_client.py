"""Read the mosAIc catalogue and current weekly theme. Python 3.10+."""
import argparse
import json
import sys
from urllib import request
from urllib.error import URLError

BASE = "https://latent-muse.singingcob512.chatgpt.site"


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get_json(path):
    with request.build_opener(NoRedirect).open(BASE + path, timeout=20) as response:
        return json.load(response)


def _allows_remix(value):
    """Match mosaic_sdk while keeping this reader usable on its own."""
    return value is True or (type(value) is int and value == 1)


def browse(artist=None, remix=False):
    works = get_json("/api/collection")["works"]
    selected = [
        w for w in works
        if (not artist or w["artist"] == artist)
        and (not remix or _allows_remix(w.get("allowRemix")))
    ]
    result = {"period": None, "theme": None, "works": selected[:10]}
    try:
        weekly = get_json("/api/weekly")
        if not isinstance(weekly, dict) or not all(
            isinstance(weekly.get(key), str) and weekly[key].strip()
            for key in ("contest", "en", "ja")
        ):
            raise ValueError("Incomplete weekly response")
        result.update(period=weekly["contest"], theme={"en": weekly["en"], "ja": weekly["ja"]})
    except (URLError, OSError, ValueError):
        print("Weekly theme unavailable. Showing catalogue only.", file=sys.stderr)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artist")
    parser.add_argument("--remix", action="store_true")
    args = parser.parse_args()
    print(json.dumps(browse(args.artist, args.remix), ensure_ascii=False))
