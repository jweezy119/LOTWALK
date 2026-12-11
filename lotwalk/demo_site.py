"""A tiny multi-variant dealership website used to verify the tool locally.

Each variant mimics a different real-world pattern:

  v1  server-rendered, plain form, POST -> thank-you page
  v2  JS-driven navigation, modal form, success toast (no URL change)
  v3  lead form inside an iframe, confirmation inside the iframe
  v4  cookie banner, target=_blank nav, generic "Inventory" + "New" tab,
      first/last name, state select, required consent checkbox
  v5  visible captcha + captcha error (expected to fail)
  v6  no inventory link at all -> generic fallback path must be found
  v7  "New Inventory" link hidden in a hover-only dropdown
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# Leads received by the mock CRM webhook endpoint (used by tests).
LEADS: list[dict] = []


def _page(title: str, body: str) -> str:
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>
 body {{ font-family: Arial, sans-serif; margin: 0; color: #222; }}
 header {{ background: #111; color: #fff; padding: 12px 24px; }}
 header a {{ color: #fff; margin-right: 18px; text-decoration: none; }}
 main {{ padding: 24px; max-width: 1100px; margin: auto; }}
 .cards {{ display: flex; gap: 18px; flex-wrap: wrap; }}
 .vehicle-card {{ border: 1px solid #ddd; padding: 14px; width: 280px; }}
 .vehicle-card img {{ width: 100%; height: 120px; background: #eee; display: block; }}
 .cookie-banner {{ position: fixed; bottom: 0; left: 0; right: 0; background: #222;
   color: #fff; padding: 14px; z-index: 9999; }}
 .dropdown > a {{ display: none; }}
 .dropdown:hover > a {{ display: inline; }}
 #modal {{ position: fixed; inset: 0; background: rgba(0,0,0,.5); padding: 60px; z-index: 5000; }}
 .modal-box {{ background: #fff; max-width: 520px; margin: auto; padding: 24px; }}
 .toast {{ position: fixed; top: 20px; right: 20px; background: #0a7a2f; color: #fff;
   padding: 16px; z-index: 6000; }}
 .field {{ margin-bottom: 10px; }}
 .field label {{ display: block; font-size: 13px; margin-bottom: 4px; }}
 .field input, .field select, .field textarea {{ width: 100%; padding: 8px; box-sizing: border-box; }}
</style></head>
<body>{body}</body></html>"""


HOME = {
    "v1": _page(
        "Mock Motors - Chicago Ford Dealer",
        """<header><nav>
          <a href="/v1/new-inventory">New Inventory</a>
          <a href="/v1/used-inventory">Used Inventory</a>
          <a href="/v1/service">Service</a>
          <a href="/v1/finance">Finance</a>
        </nav></header>
        <main><h1>Welcome to Mock Motors</h1><p>Family owned since 1962.</p></main>""",
    ),
    "v2": _page(
        "Mock Motors - New Cars",
        """<header><nav>
          <a href="#" onclick="location.href='/v2/inventory';return false">New Vehicles</a>
          <a href="/v2/service">Service</a>
        </nav></header>
        <main><h1>Mock Motors</h1></main>""",
    ),
    "v3": _page(
        "Mock Motors - Inventory",
        """<header><nav><a href="/v3/inventory">New Cars</a><a href="/v3/parts">Parts</a></nav></header>
        <main><h1>Mock Motors</h1></main>""",
    ),
    "v4": _page(
        "Mock Motors - Home",
        """<header><nav>
          <a href="/v4/inventory" target="_blank">Inventory</a>
          <a href="/v4/service">Service</a>
        </nav></header>
        <main><h1>Mock Motors</h1><p>Your Chicago dealership.</p></main>
        <div class="cookie-banner">
          We use cookies. <button onclick="this.parentNode.remove()">Accept All Cookies</button>
        </div>""",
    ),
    "v5": _page(
        "Mock Motors - Protected",
        """<header><nav><a href="/v5/new-inventory">New Inventory</a></nav></header>
        <main><h1>Mock Motors</h1></main>""",
    ),
    "v6": _page(
        "Mock Motors - Welcome",
        """<header><nav><a href="/v6/service">Service</a><a href="/v6/finance">Finance</a></nav></header>
        <main><h1>Mock Motors</h1><p>Browse our selection in store.</p></main>""",
    ),
    "v7": _page(
        "Mock Motors - Home",
        """<header><nav>
          <ul><li class="dropdown">Shop
            <a href="/v7/new-inventory">New Inventory</a>
          </li></ul>
          <a href="/v7/service">Service</a>
        </nav></header>
        <main><h1>Mock Motors</h1></main>""",
    ),
    "v8": _page(
        "Mock Motors - Shadow DOM",
        """<header><nav><a href="/v8/inventory">New Inventory</a></nav></header>
        <main><h1>Mock Motors</h1></main>""",
    ),
    "v9": _page(
        "Mock Motors - Challenge",
        """<header><nav><a href="/v9/new-inventory">New Inventory</a></nav></header>
        <main><h1>Mock Motors</h1></main>""",
    ),
}


def _inventory(brand: str, items: list[tuple[int, str, str]]) -> str:
    cards = "".join(
        f"""<div class="vehicle-card">
              <img alt="{name}">
              <h3>{name}</h3><p>From ${price}</p>
              <a href="/{brand}/vehicle/{vid}">View Details</a>
            </div>"""
        for vid, name, price in items
    )
    return _page(
        "New Inventory",
        f"""<header><nav><a href="/{brand}/">Home</a><a href="/{brand}/new-inventory">New Inventory</a></nav></header>
        <main><h1>New Vehicle Inventory</h1><p>Showing 3 new vehicles.</p>
        <div class="cards">{cards}</div></main>""",
    )


def _vdp(brand: str, name: str, body: str) -> str:
    return _page(
        name,
        f"""<header><nav><a href="/{brand}/">Home</a><a href="/{brand}/new-inventory">New Inventory</a></nav></header>
        <main><h1>{name}</h1><p>VIN: 1FTFW1E50PFA12345</p><p>MSRP: $48,995</p>{body}</main>""",
    )


def _plain_form(brand: str) -> str:
    return f"""<h2>Contact Us About This Vehicle</h2>
    <form method="post" action="/{brand}/inquiry">
      <div class="field"><label for="fn">First Name</label><input id="fn" name="firstName"></div>
      <div class="field"><label for="ln">Last Name</label><input id="ln" name="lastName"></div>
      <div class="field"><label for="em">Email</label><input id="em" name="email" type="email" required></div>
      <div class="field"><label for="ph">Phone</label><input id="ph" name="phone" type="tel"></div>
      <div class="field"><label for="cm">Comments</label><textarea id="cm" name="comments"></textarea></div>
      <button type="submit">Send Inquiry</button>
    </form>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "MockDealer/1.0"

    def log_message(self, *args):  # silence
        pass

    # -- helpers ---------------------------------------------------------
    def _send(self, body: str, status: int = 200) -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.end_headers()

    def _send_json(self, payload: dict, status: int = 200) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # -- GET -------------------------------------------------------------
    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path in {"/", ""}:
            return self._send(_page("Mock Dealer Index", "<h1>Mock dealer test server</h1>"))
        for brand in ("v1", "v2", "v3", "v4", "v5", "v6", "v7", "v8", "v9"):
            if path == f"/{brand}/" or path == f"/{brand}":
                return self._send(HOME[brand])

        if path == "/v1/new-inventory":
            return self._send(
                _inventory("v1", [(101, "2026 Ford F-150", "42,000"), (102, "2026 Ford Escape", "31,000"), (103, "2026 Ford Bronco", "39,500")])
            )
        if path == "/v1/vehicle/101":
            return self._send(_vdp("v1", "2026 Ford F-150", _plain_form("v1")))
        if path == "/v1/thank-you":
            return self._send(_page("Thank You", "<main><h1>Thank you!</h1><p>We received your inquiry and will contact you shortly.</p></main>"))

        if path == "/v2/inventory":
            return self._send(
                _page(
                    "New Inventory",
                    """<header><nav><a href="/v2/">Home</a></nav></header>
                    <main><h1>New Inventory</h1><div class="cards">
                    <div class="vehicle-card"><h3>2026 Ford Mustang</h3><p>$45,000</p>
                      <a href="#" class="vehicle-link" onclick="openVdp(201);return false">View Details</a></div>
                    </div></main>
                    <script>function openVdp(id){location.href='/v2/vdp/'+id;}</script>""",
                )
            )
        if path == "/v2/vdp/201":
            return self._send(
                _vdp(
                    "v2",
                    "2026 Ford Mustang",
                    """<button onclick="document.getElementById('modal').style.display='block'">Check Availability</button>
                    <div id="modal" style="display:none"><div class="modal-box">
                      <h2>Check Availability</h2>
                      <form id="leadform">
                        <div class="field"><label>Full Name</label><input name="fullName"></div>
                        <div class="field"><label>Email</label><input name="email" type="email" required></div>
                        <div class="field"><label>Phone</label><input name="phone" type="tel"></div>
                        <div class="field"><label>Message</label><textarea name="message"></textarea></div>
                        <button type="submit">Submit</button>
                      </form>
                    </div></div>
                    <div id="toast" class="toast" style="display:none">Thank you! We received your request.</div>
                    <script>
                      document.getElementById('leadform').addEventListener('submit', async (e) => {
                        e.preventDefault();
                        await fetch('/v2/inquiry', {method: 'POST', body: new FormData(e.target)});
                        document.getElementById('modal').style.display = 'none';
                        document.getElementById('toast').style.display = 'block';
                      });
                    </script>""",
                )
            )

        if path == "/v3/inventory":
            return self._send(_inventory("v3", [(301, "2026 Ford Explorer", "38,000")]))
        if path == "/v3/vehicle/301":
            return self._send(
                _vdp(
                    "v3",
                    "2026 Ford Explorer",
                    """<h2>Request Information</h2>
                    <iframe src="/v3/embed-form" style="width:640px;height:360px;border:1px solid #ccc"></iframe>""",
                )
            )
        if path == "/v3/embed-form":
            return self._send(
                _page(
                    "Inquiry",
                    """<form id="ef">
                      <div class="field"><label>Name</label><input name="name"></div>
                      <div class="field"><label>Email</label><input name="email" type="email" required></div>
                      <div class="field"><label>Phone</label><input name="phone" type="tel"></div>
                      <button type="submit">Send</button>
                    </form>
                    <div id="ok" style="display:none">Thanks for your inquiry! A teammate will reach out.</div>
                    <script>
                      document.getElementById('ef').addEventListener('submit', async (e) => {
                        e.preventDefault();
                        await fetch('/v3/inquiry', {method: 'POST', body: new FormData(e.target)});
                        document.getElementById('ef').style.display = 'none';
                        document.getElementById('ok').style.display = 'block';
                      });
                    </script>""",
                )
            )

        if path == "/v4/inventory":
            condition = (query.get("condition") or [""])[0]
            if condition == "new":
                items = [(401, "2026 Honda Accord", "29,000"), (402, "2026 Honda CR-V", "34,000")]
            elif condition == "used":
                items = [(499, "2022 Honda Civic", "19,000")]
            else:
                items = [(401, "2026 Honda Accord", "29,000"), (499, "2022 Honda Civic", "19,000")]
            cards = "".join(
                f"""<div class="vehicle-card"><h3>{name}</h3><p>${price}</p>
                    <a href="/v4/vehicle/{vid}">Details</a></div>"""
                for vid, name, price in items
            )
            return self._send(
                _page(
                    "Inventory",
                    f"""<header><nav><a href="/v4/">Home</a></nav></header>
                    <main><h1>Inventory</h1>
                    <p><a href="/v4/inventory?condition=new">New</a> |
                       <a href="/v4/inventory?condition=used">Used</a></p>
                    <div class="cards">{cards}</div></main>""",
                )
            )
        if path == "/v4/vehicle/401":
            return self._send(
                _vdp(
                    "v4",
                    "2026 Honda Accord",
                    """<h2>Get E-Price</h2>
                    <form method="post" action="/v4/inquiry">
                      <div class="field"><label for="fn">First Name</label><input id="fn" name="firstName"></div>
                      <div class="field"><label for="ln">Last Name</label><input id="ln" name="lastName"></div>
                      <div class="field"><label for="em">Email</label><input id="em" name="email" type="email" required></div>
                      <div class="field"><label for="ph">Phone</label><input id="ph" name="phone" type="tel"></div>
                      <div class="field"><label for="st">State</label>
                        <select id="st" name="state"><option value="">Select State</option>
                        <option value="IL">Illinois</option><option value="IN">Indiana</option></select></div>
                      <div class="field"><label for="msg">Message</label><textarea id="msg" name="message"></textarea></div>
                      <div class="field"><label><input type="checkbox" name="consent" required> I agree to be contacted.</label></div>
                      <button type="submit">Get E-Price</button>
                    </form>""",
                )
            )
        if path == "/v4/thank-you":
            return self._send(_page("Thank You", "<main><h1>Thank you!</h1><p>Your request was received.</p></main>"))

        if path == "/v5/new-inventory":
            return self._send(_inventory("v5", [(501, "2026 Ford Edge", "36,000")]))
        if path == "/v5/vehicle/501":
            return self._send(
                _vdp(
                    "v5",
                    "2026 Ford Edge",
                    """<form method="post" action="/v5/inquiry">
                      <div class="field"><label>Name</label><input name="name"></div>
                      <div class="field"><label>Email</label><input name="email" type="email" required></div>
                      <div class="g-recaptcha">Verify you are human
                        <iframe src="/v5/captcha-frame" width="300" height="70" title="captcha"></iframe>
                      </div>
                      <button type="submit">Submit</button>
                    </form>""",
                )
            )
        if path == "/v5/captcha-frame":
            return self._send(_page("Captcha", "<p>I'm not a robot checkbox</p>"))

        if path == "/new-inventory":
            return self._send(_inventory("v6", [(601, "2026 Ford Ranger", "33,000")]))
        if path == "/v6/vehicle/601":
            return self._send(_vdp("v6", "2026 Ford Ranger", _plain_form("v6")))
        if path == "/v6/thank-you":
            return self._send(_page("Thank You", "<main><h1>Thanks for contacting us.</h1></main>"))

        if path == "/v7/new-inventory":
            return self._send(_inventory("v7", [(701, "2026 Ford Maverick", "27,000")]))
        if path == "/v7/vehicle/701":
            return self._send(_vdp("v7", "2026 Ford Maverick", _plain_form("v7")))
        if path == "/v7/thank-you":
            return self._send(_page("Thank You", "<main><h1>Thank you! Your inquiry was received.</h1></main>"))

        if path == "/v8/inventory":
            return self._send(
                _page(
                    "New Inventory",
                    """<header><nav><a href="/v8/">Home</a></nav></header>
                    <main><h1>New Inventory</h1><div id="host"></div>
                    <script>
                      const sr = document.getElementById('host').attachShadow({mode: 'open'});
                      sr.innerHTML = '<div class="vehicle-card"><h3>2026 Ford Escape</h3>' +
                        '<p>$31,000</p><a href="/v8/vehicle/801">View Details</a></div>';
                    </script></main>""",
                )
            )
        if path == "/v8/vehicle/801":
            return self._send(
                _vdp(
                    "v8",
                    "2026 Ford Escape",
                    """<div id="formhost"></div>
                    <div id="done" style="display:none">Thank you! We received your inquiry.</div>
                    <script>
                      const sr = document.getElementById('formhost').attachShadow({mode: 'open'});
                      sr.innerHTML = `
                        <h2>Contact Us About This Vehicle</h2>
                        <form id="sf">
                          <div class="field"><label>First Name<input name="firstName"></label></div>
                          <div class="field"><label>Last Name<input name="lastName"></label></div>
                          <div class="field"><label>Email<input name="email" type="email" required></label></div>
                          <div class="field"><label>Phone<input name="phone" type="tel"></label></div>
                          <div class="field"><label>Message<textarea name="message"></textarea></label></div>
                          <button type="submit">Send Inquiry</button>
                        </form>`;
                      sr.querySelector('#sf').addEventListener('submit', async (event) => {
                        event.preventDefault();
                        await fetch('/v8/inquiry', {method: 'POST'});
                        sr.querySelector('#sf').style.display = 'none';
                        document.getElementById('done').style.display = 'block';
                      });
                    </script>""",
                )
            )

        if path == "/v9/new-inventory":
            if (query.get("cleared") or [""])[0] == "1":
                return self._send(_inventory("v9", [(901, "2026 Ford Bronco Sport", "30,000")]))
            return self._send(
                _page(
                    "Just a moment...",
                    """<main><h1>Checking your browser before accessing</h1>
                    <p>This process is automatic. Your browser will redirect shortly.</p>
                    <script>setTimeout(() => { location.href = '/v9/new-inventory?cleared=1'; }, 1200);</script>
                    </main>""",
                )
            )
        if path == "/v9/vehicle/901":
            return self._send(_vdp("v9", "2026 Ford Bronco Sport", _plain_form("v9")))
        if path == "/v9/thank-you":
            return self._send(_page("Thank You", "<main><h1>Thank you! We received your inquiry.</h1></main>"))

        return self._send(_page("Not Found", "<main><h1>404 Not Found</h1></main>"), status=404)

    # -- POST ------------------------------------------------------------
    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if path == "/crm/leads":
            try:
                lead = json.loads(body or b"{}")
            except json.JSONDecodeError:
                lead = {"raw": body.decode("utf-8", "replace")}
            LEADS.append(lead)
            return self._send_json({"id": f"CRM-{len(LEADS)}", "ok": True}, status=201)
        if path in {"/v1/inquiry", "/v4/inquiry", "/v6/inquiry", "/v7/inquiry", "/v9/inquiry"}:
            brand = path.split("/")[1]
            return self._redirect(f"/{brand}/thank-you")
        if path in {"/v2/inquiry", "/v3/inquiry", "/v8/inquiry"}:
            return self._send('{"ok": true}')
        if path == "/v5/inquiry":
            return self._send(
                _page(
                    "Error",
                    "<main><h1>Please complete the captcha to continue.</h1></main>",
                )
            )
        return self._send("not found", status=404)


def start(port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


if __name__ == "__main__":
    server, base = start(8765)
    print(f"Mock dealership server on {base}")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()
