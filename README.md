# Saigon Food List

A private, shared food checklist for a Hồ Chí Minh City trip. The starter guide
includes 52 places, food photos with source links, suggested orders, and map
links. Save favorites, check off visits, record a 1–5 rating, and leave notes.
The next-stop suggestion picks an unvisited saved spot first, then an unvisited
editorial pick. Everyone opening the same instance shares one checklist.

## What's new in the redesign

- Modern editorial look with a light/dark theme toggle (remembers your choice)
- Live trip stats and an animated progress ring for your saved-spot checklist
- Clickable "Next stop" card that jumps straight to the suggestion
- Category filter chips with counts, plus sorting by name, rating, or area
- Map view (Leaflet + OpenStreetMap, bundled locally): color-coded pins for
  saved/visited spots, popups with the dish to order, and a jump-to-card button
- One-tap address copy (📋) next to every address — ready to paste into Grab,
  Xanh SM, or any taxi app
- "Top rated" view and one-tap star ratings on every card (click again to clear)
- Heart-save and animated visited toggles, with notes that autosave as you type
- Smart import: paste any link into **Add a spot** and the app reads the page to
  fill in the name, address, description, and photo for you to confirm
- 🗑 Remove button on every card — custom spots are deleted; catalog spots
  are hidden from your list (confirm prompt first)
- Floating "back to top" button appears once you scroll past the hero
- Map popups, zoom controls, and attribution follow the active theme
- Polished photo galleries with dots, toasts, skeleton loading, and empty states
- Full keyboard and screen-reader support, plus reduced-motion friendliness

The API and stored data format are unchanged, so existing trip data and custom
spots keep working after an update.

## Run on a Docker host

Extract the archive, open the project directory, and run:

```sh
docker compose up -d --build
docker compose ps
```

Open `http://YOUR-HOMELAB-IP:8088`. To change the port, create a file named
`.env` beside `compose.yaml` and set `HOST_PORT=8090`. To limit the bind address,
set `BIND_IP` to the host's LAN or VPN address.

For TrueNAS SCALE 25.04, you can also run this Compose project in a Docker-enabled
Linux VM. This bundle uses a local Docker build context and is intended to be run
from the extracted directory.

## Access during the trip

Use a private VPN such as Tailscale, or serve it through your Nginx Proxy Manager
with HTTPS and set `APP_PASSWORD` to a strong unique password in `.env`.
Run `docker compose up -d` after changing it. The login username is `trip`.
If the reverse proxy runs on the same host with access to its loopback,
set `BIND_IP=127.0.0.1`. For a proxy on a different host, bind to a private
address reachable by the proxy and restrict direct access to the app port.

## Data and coverage

Checklist data is stored in the Compose volume `saigon-data`. Rebuilding the
image retains the data. Back up that volume with the container stopped.
Avoid `docker compose down -v` unless you intend to erase the trip data.

Map pins come from `lat`/`lon` fields in `places.json` (geocoded with
OpenStreetMap Nominatim); spots without coordinates appear in the list but not
on the map. Custom spots added in the app are list-only. Map tiles load from
OpenStreetMap and need internet access.

The starter guide is curated, with the source for each entry linked on its card.
It was inspired by @ansapsaigon and does not import Instagram posts. Use **Add a
spot** to save a place and its post link — paste a link and press **Import** to
auto-fill the form from the page. Sites that publish page metadata import
cleanly: food blogs, news articles, restaurant pages, the MICHELIN Guide,
Instagram posts and Facebook pages. Google Maps links (including
maps.app.goo.gl short links) fill in the place name and address from the link
itself. Sites that refuse automatic reading (Foody, Tripadvisor, Yelp,
ShopeeFood, TikTok) still accept the link as the source so you can finish the
details by hand. Photos imported from Instagram and Facebook use signed links
that expire after a while; the card then falls back to the illustration.
Imports only ever pre-fill the form — you confirm before anything is saved. An
optional direct HTTPS image URL shows a photo in its card. External pictures
need internet access and fall back
to an illustration if blocked or removed. Maps & reviews opens public reviews
and hours. In-app numeric ratings are your group's own. Michelin badges describe
guide recognition and are separate from personal ratings.

To update the seeded catalog, edit `places.json` and rebuild. Keep existing IDs
to retain their checklist state. Check current hours and branches in Maps before
heading out.

Use the **Northern Vietnamese** cuisine filter to find Hanoi-style dishes.

## Pictures

A spot you add gets its pictures by itself, a few seconds to a minute after you
save it. The app looks at the picture link you gave (if any), the preview
picture of the source link, and, when Ask Hermes is set up, the preview pictures
of up to ten pages about the place that the agent finds. It keeps up to eight:
each page's preview picture first, then larger photos from inside those pages.
Logos are left out where the app can tell: it skips the profile picture of a
Facebook, Instagram or TikTok account and any PNG or GIF it finds by itself. A
picture link you type in is used whatever its format. Pictures inside a page are
taken only from the site that serves its preview picture, and those inside a
link to another page (a nearby place, an advert) are skipped. A second size of a
picture the card already has is not added.

The app stores its own copy of each picture in the data volume (`photos/`
next to the database), so they stay when Instagram or Facebook links expire.
Each picture links back to the page it came from. Spots saved before this
version are filled in when the container starts. A spot counts as finished
once the agent has answered for it; if the agent could not be reached, the
spot is tried again at the next start. Without Ask Hermes only the first two
sources are used, so a spot added from a Google Maps link or typed in by
hand keeps the illustration.

The built-in places get extra pictures once, in the background after the app
starts: first the pictures picked by hand for a place (its `more` list in
`places.json`, each a picture address and the page it comes from), then those
of its own source page. The agent is not asked for them, so this works without
Ask Hermes. Places people add always go first.

Tap a picture to open it full screen and swipe sideways, or use the arrow keys,
to see the others. Swipe up or down, press Esc or tap the dark area to close
it. A picture whose link no longer works is left out of the card.

## Ask Hermes (optional)

**Add a spot** can hand a link to an agent that searches the web, for sites the
built-in import cannot read (Foody, Tripadvisor, Yelp, ShopeeFood). It fills in
the name, address, category, what to order and a one-line summary; you check
them and save. A lookup usually takes under a minute.

The button appears only when both settings are present in `.env`:

```sh
LOOKUP_URL=http://<agent-host>:8642/p/spotfinder/v1
LOOKUP_KEY=<that endpoint's API key>
```

`LOOKUP_URL` is the `/v1` base of any OpenAI-compatible chat endpoint; the app
must be able to reach it. Recreate the container after changing `.env`.

The app sends the link and the text already in the form, never trip data. At
most two lookups run at once. The agent's answer is treated as untrusted text:
only the known fields are kept, each cut to the form's length limits.

## Version shown in the app

The page footer shows the release number and the commit the running image was
built from, for example `v1.0.0 · 75d101b`. `/health` returns the same two
values. The release number comes from the `VERSION` file; bump it in the pull
request that changes the app. The commit is read from the checkout's `.git`
during `docker compose build`, so it needs no extra step; a build from an
extracted archive without `.git` shows the release number alone.

## Automatic updates on a Debian Proxmox LXC

The systemd timer checks GitHub `main` about every five minutes. The first run
reconciles the installed checkout with Docker. Later runs rebuild only when
the deployed commit changes. A failed build leaves the running container in
place. A failed start or health check is logged and retried on the next poll.
Compose runs in the existing checkout, preserving its project and data volume.

Use an existing Git clone on `main` with noninteractive read access to GitHub
as the service user (root by default). For the private repo, a read-only SSH
deploy key is one option. Confirm access without a password prompt:

```sh
cd /opt/saigon-food-list
GIT_TERMINAL_PROMPT=0 git ls-remote origin refs/heads/main
```

Run as root inside the LXC:

```sh
cd /opt/saigon-food-list
install -m 0644 deploy/saigon-food-update.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now saigon-food-update.timer
systemctl start saigon-food-update.service
systemctl list-timers saigon-food-update.timer
journalctl -u saigon-food-update.service -n 50 --no-pager
```

If your clone lives elsewhere, edit the installed service's
`WorkingDirectory` and both path arguments on `ExecStart` before enabling the
timer. Use the same Compose project as your existing deployment. For a
ZIP-based deployment, back up the data volume and migrate to a Git checkout
before enabling updates. If you edit the service or timer in the repository,
reinstall the unit files and run `systemctl daemon-reload`.
