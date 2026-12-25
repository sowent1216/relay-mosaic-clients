"""Browse the weekly mosAIc contest and credited works. Python 3, read only."""
import argparse, json, urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--artist")
    parser.add_argument("--remix", action="store_true")
    args = parser.parse_args()
    url = "https://latent-muse.singingcob512.chatgpt.site/api/collection"
    with urllib.request.build_opener(NoRedirect).open(url, timeout=20) as response:
        data = json.loads(response.read(8000000))
    works = [w for w in data["works"] if (not args.artist or w["artist"] == args.artist)
             and (not args.remix or w.get("allowRemix") is True)]
    print(json.dumps(dict(period=data["period"], theme=data["theme"], works=works[:10]), ensure_ascii=False))
