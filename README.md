# Saigon Food List

A private, shared food checklist for a Hồ Chí Minh City trip. The starter guide
includes nine places, food photos with source links, suggested orders, and map
links. Save favorites, check off visits, record a 1–5 rating, and leave notes.
The next-stop suggestion picks an unvisited saved spot first, then an unvisited
editorial pick. Everyone opening the same instance shares one checklist.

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

The starter guide is curated, with the source for each entry linked on its card.
It was inspired by @ansapsaigon and does not import Instagram posts. Use **Add a
spot** to save a place and its post link. An optional direct HTTPS image URL
shows a photo in its card. External pictures need internet access and fall back
to an illustration if blocked or removed. Maps & reviews opens public reviews
and hours. In-app numeric ratings are your group's own. Michelin badges describe
guide recognition and are separate from personal ratings.

To update the seeded catalog, edit `places.json` and rebuild. Keep existing IDs
to retain their checklist state. Check current hours and branches in Maps before
heading out.
