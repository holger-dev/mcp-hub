"""BookStack-Wiki über dessen REST-Schnittstelle (Anmeldung per API-Token)."""
import requests


class WikiError(Exception):
    pass


class Wiki:
    def __init__(self, base_url: str, token_id: str, token_secret: str):
        self.base = base_url.rstrip("/")
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Token {token_id}:{token_secret}", "Accept": "application/json",
                               "User-Agent": "mcp-hub/1.0"})

    def call(self, method: str, path: str, data=None, params=None):
        try:
            r = self.s.request(method, self.base + "/api" + path, json=data, params=params, timeout=40)
        except requests.RequestException as e:
            raise WikiError(f"Wiki nicht erreichbar: {type(e).__name__}") from None
        if r.status_code == 401:
            raise WikiError("Anmeldung abgelehnt (Token-ID oder Token-Secret falsch, oder der Nutzer darf die API nicht verwenden).")
        if r.status_code == 403:
            raise WikiError("Keine Berechtigung für diese Aktion im Wiki.")
        if r.status_code == 404:
            raise WikiError("Im Wiki nicht gefunden.")
        if r.status_code == 429:
            raise WikiError("Das Wiki bremst gerade (zu viele Anfragen). Bitte kurz warten.")
        if r.status_code >= 400:
            try:
                err = r.json().get("error") or {}
                msg = err.get("message") or str(err.get("validation") or "")
            except Exception:
                msg = ""
            raise WikiError(f"Wiki meldet Status {r.status_code}. {msg}".strip())
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            raise WikiError("Unlesbare Antwort vom Wiki. Stimmt die Adresse?") from None

    def url(self, kind: str, item: dict) -> str:
        """Adresse einer Seite in der Weboberfläche, soweit sie sich aus der Antwort ergibt."""
        if item.get("url"):
            return item["url"]
        if kind == "page" and item.get("book_slug") and item.get("slug"):
            return f"{self.base}/books/{item['book_slug']}/page/{item['slug']}"
        return ""

    def books(self) -> list:
        return (self.call("GET", "/books", params={"count": 500, "sort": "+name"}) or {}).get("data", [])

    def book(self, book_id: int) -> dict:
        return self.call("GET", f"/books/{int(book_id)}")

    def search(self, query: str, count: int = 20) -> list:
        return (self.call("GET", "/search", params={"query": query, "count": count}) or {}).get("data", [])

    def page(self, page_id: int) -> dict:
        return self.call("GET", f"/pages/{int(page_id)}")

    def create_page(self, name: str, markdown: str, book_id=None, chapter_id=None) -> dict:
        data = {"name": name, "markdown": markdown}
        if chapter_id:
            data["chapter_id"] = int(chapter_id)
        elif book_id:
            data["book_id"] = int(book_id)
        else:
            raise WikiError("Bitte book_id oder chapter_id angeben.")
        return self.call("POST", "/pages", data)

    def update_page(self, page_id: int, fields: dict) -> dict:
        return self.call("PUT", f"/pages/{int(page_id)}", fields)

    def delete_page(self, page_id: int):
        self.call("DELETE", f"/pages/{int(page_id)}")

    def create_chapter(self, book_id: int, name: str, description: str = "") -> dict:
        return self.call("POST", "/chapters", {"book_id": int(book_id), "name": name, "description": description})
