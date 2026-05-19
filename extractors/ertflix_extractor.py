import json
import re

import requests
from bs4 import BeautifulSoup

from utils.extractor_utils import pad_season_or_episode

_NAGRA_BASE = "https://api.ertflix.opentv.com"
_NAGRA_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en_GB",
    "nagra-device-type": "Browser",
    "nagra-target": "Desktop",
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
}


class ErtflixExtractor:
    def __init__(self, url):
        self.index_url = ""
        self.base_url = ""
        self.url = url

        self._episodes = None        # populated when "download all" is chosen
        self._resolution_index = None  # remembered after first selection

        if "#/details/" in url:
            self._init_new_api()
        else:
            self._init_old_api()

        if self._episodes is None:
            self.chunklist = self.obtain_chunklist()

    # ---- New Nagra/OpenTV API (ertflix.gr/#/details/ERT_DXXXXXX) ----

    def _init_new_api(self):
        self.id = self.url.split("#/details/")[-1].strip("/")
        self._token = self._get_anonymous_token()
        mediacard = self._fetch_vod_mediacard(self.id)

        uri = (mediacard.get("media") or [{}])[0].get("uri")
        if uri:
            self.title = re.sub(r'[:/|"\\]', "-", mediacard["Title"])
            self.index_url = uri.replace(".mpd", ".m3u8")
            self.index = requests.get(self.index_url).text
        else:
            # Series landing page — resolve through season → episode hierarchy
            result = self._select_series_episode(mediacard)
            if isinstance(result, list):
                self._episodes = result  # "download all" was chosen
            else:
                self.title, self.index_url = result
                self.index = requests.get(self.index_url).text

    def _get_anonymous_token(self):
        resp = requests.post(
            f"{_NAGRA_BASE}/ias/v2/anonymoustoken",
            json={},
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/plain, */*",
                "tenantid": "nagra",
                "User-Agent": _NAGRA_HEADERS["User-Agent"],
            },
        )
        resp.raise_for_status()
        return resp.json()["access_token"]

    def _auth_headers(self):
        return {"Authorization": f"Bearer {self._token}", **_NAGRA_HEADERS}

    def _fetch_vod_mediacard(self, content_id):
        resp = requests.get(
            f"{_NAGRA_BASE}/metadata/v1/vod/{content_id}/mediacard",
            params={"deviceType": "Browser"},
            headers=self._auth_headers(),
        )
        resp.raise_for_status()
        return resp.json()

    def _fetch_series_mediacard(self, series_id):
        resp = requests.get(
            f"{_NAGRA_BASE}/metadata/v1/series/{series_id}/mediacard",
            params={"deviceType": "Browser"},
            headers=self._auth_headers(),
        )
        resp.raise_for_status()
        return resp.json()

    def _fetch_season_episodes(self, season_id):
        filt = json.dumps({"editorial.seasonRef": season_id, "locale": "en_GB"})
        resp = requests.get(
            f"{_NAGRA_BASE}/metadata/delivery/v2/ERT/vod/editorials",
            params={"filter": filt, "sort": '[["editorial.episodeNumber",1]]'},
            headers=self._auth_headers(),
        )
        resp.raise_for_status()
        return resp.json().get("editorials", [])

    def _select_series_episode(self, mediacard):
        master_series = mediacard.get("MasterSeries")
        if not master_series:
            print("Episode stream not available.")
            exit(0)

        series_mc = self._fetch_series_mediacard(master_series)
        seasons = series_mc.get("series", {}).get("seasons", [])
        if not seasons:
            print("No seasons found for this series.")
            exit(0)

        series_title = re.sub(r'[:/|"\\]', "-", series_mc.get("Title", master_series))

        # Gather all episodes across all seasons, tracking season number
        all_episodes = []
        for season_num, season in enumerate(seasons, start=1):
            season_id = season["id"]
            season_title = season.get("Title", season_id)
            for ep in self._fetch_season_episodes(season_id):
                all_episodes.append({
                    "id": ep["id"],
                    "series_title": series_title,
                    "season_num": season_num,
                    "season_title": season_title,
                    "episode_number": ep.get("episodeNumber", ""),
                    "title": ep.get("Title", ep["id"]),
                })

        if not all_episodes:
            print("No episodes found.")
            exit(0)

        print("[a] Download all episodes")
        for i, ep in enumerate(all_episodes):
            print(f"[{i}] {ep['season_title']} - E{ep['episode_number']} - {ep['title']}")

        raw = input("\nΔιαλέξτε Επεισόδιο | Select Episode\n").strip().lower()

        if raw == "a":
            return all_episodes  # caller will store in self._episodes

        chosen = all_episodes[int(raw)]

        ep_mc = self._fetch_vod_mediacard(chosen["id"])
        uri = (ep_mc.get("media") or [{}])[0].get("uri")
        if not uri:
            print("Selected episode stream not available.")
            exit(0)

        ep_title = re.sub(r'[:/|"\\]', "-", chosen["title"])
        s_num = pad_season_or_episode(chosen["season_num"])
        ep_num = pad_season_or_episode(chosen["episode_number"])
        title = f"{series_title} s{s_num}e{ep_num} - {ep_title}"

        return title, uri.replace(".mpd", ".m3u8")

    def iter_stream_data(self):
        """Yield one stream-data dict per episode.

        For single-episode downloads this yields exactly once (same as obtain_data()).
        For "download all" this yields once per episode, prompting resolution per episode.
        """
        if self._episodes is None:
            yield self.obtain_data()
            return

        for ep in self._episodes:
            ep_mc = self._fetch_vod_mediacard(ep["id"])
            uri = (ep_mc.get("media") or [{}])[0].get("uri")
            if not uri:
                print(f"Skipping {ep['title']} — stream not available")
                continue

            self.index_url = uri.replace(".mpd", ".m3u8")
            self.index = requests.get(self.index_url).text

            s_num = pad_season_or_episode(ep["season_num"])
            ep_num = pad_season_or_episode(ep["episode_number"])
            ep_title = re.sub(r'[:/|"\\]', "-", ep["title"])
            self.title = f"{ep['series_title']} s{s_num}e{ep_num} - {ep_title}"

            self.chunklist = self.obtain_chunklist()
            yield self.obtain_data()

    # ---- Old API (ertflix.gr/vod/vod.NNNNN or /series/ser.NNNNN) ----

    def _init_old_api(self):
        self.html = requests.get(self.url).text
        self.title = self.obtain_title()
        self.id = self.obtain_id()
        self.details = self.get_details()
        self.codename = self.get_codename()
        self.index = self.obtain_index()

    def obtain_title(self):
        soup = BeautifulSoup(self.html, "html.parser")
        title = soup.find("title").text
        title = re.sub(r'[:/|"\\]', "-", title)
        print(title)
        return title

    def obtain_id(self):
        return re.findall("(?!.*\/)[^-]*", self.url)[0]

    def get_details(self):
        params = (
            ("platformCodename", "www"),
            ("id", self.id),
            ("$headers", '{"X-Api-Date-Format":"iso","X-Api-Camel-Case":true}'),
        )
        response = requests.get(
            "https://api.app.ertflix.gr/v1/Tile/GetSeriesDetails", params=params
        )
        return json.loads(response.text)

    def select_episode(self):
        episode_list = []
        i = 0
        for season in self.details["episodeGroups"]:
            print("{}".format(season["title"]))
            for episode in season["episodes"]:
                episode_info = {}

                try:
                    episode_info["codename"] = episode["codename"]
                except KeyError:
                    raise
                for info in [
                    "episodeNumber",
                    "seasonNumber",
                    "subtitle",
                    "shortDescription",
                ]:
                    try:
                        episode_info[info] = episode[info]
                    except KeyError:
                        episode_info[info] = ""

                episode_list.append(episode_info)
                print(
                    "\t[{}] {} - {} - {}".format(
                        i,
                        episode_list[-1]["episodeNumber"],
                        episode_list[-1]["subtitle"],
                        episode_list[-1]["shortDescription"],
                    )
                )
                i += 1

        selection = int(input("\nΔιαλέξτε Επεισόδιο | Select Episode\n"))
        selected_episode = episode_list[selection]
        episode_name = re.sub(r'[:/|"\\]', "-", selected_episode["subtitle"])

        selected_episode["seasonNumber"] = pad_season_or_episode(
            selected_episode["seasonNumber"]
        )
        selected_episode["episodeNumber"] = pad_season_or_episode(
            selected_episode["episodeNumber"]
        )

        self.title = (
            f"{self.title} s{selected_episode['seasonNumber']}e"
            f"{selected_episode['episodeNumber']} - {episode_name}"
        )
        return selected_episode["codename"]

    def obtain_index(self):
        params = (("platformCodename", "www"), ("codename", self.codename))

        response = requests.get(
            "https://api.app.ertflix.gr/v1/Player/AcquireContent", params=params
        )
        data = json.loads(response.text)
        if not data["Result"]["Success"]:
            print(
                "Episode not available, please check if episode is available on "
                "the platform. If it is open an issue on github."
            )
            exit(0)

        mediafiles = data["MediaFiles"]
        mediafile = None

        for mediafile in mediafiles:
            if mediafile["RoleName"] == "main":
                break

        for index in mediafile["Formats"]:
            if ".m3u8" in index["Url"]:
                self.index_url = index["Url"]
                break

        return requests.get(self.index_url).text

    def get_codename(self):
        is_series = "ser" in self.id
        if is_series:
            return self.select_episode()
        else:
            return self.url.split("/")[-1]

    # ---- Shared methods ----

    @staticmethod
    def _format_stream_info(stream_inf):
        bandwidth = re.search(r'BANDWIDTH=(\d+)', stream_inf)
        resolution = re.search(r'RESOLUTION=\d+x(\d+)', stream_inf)
        audio_kbps = re.search(r'AUDIO="audio-\w+-(\d+)"', stream_inf)

        bw = f"{int(bandwidth.group(1)) // 1000} kbps" if bandwidth else ""
        audio = f"AAC {audio_kbps.group(1)} kbps" if audio_kbps else ""

        if resolution:
            return f"{resolution.group(1)}p | {bw} | {audio}"
        return f"Audio only | {audio}"

    def select_resolution(self):
        index = self.index
        formats = re.findall("#EXT-X-STREAM-INF.*", index)
        links = re.findall("#EXT-X-STREAM-INF.*[\r\n]+([^\r\n]+)", index)

        if self._resolution_index is None:
            for i, fmt in enumerate(formats):
                print("[{}] {}".format(i, self._format_stream_info(fmt)))
            self._resolution_index = int(
                input("Διαλέξτε επιθυμητή ανάλυση | Select wanted format\n")
            )

        return links[self._resolution_index]

    def obtain_chunklist(self):
        self.base_url = re.findall(".*\/", self.index_url)[0]
        stream_suffix = self.select_resolution()
        chunklist_url = self.base_url + stream_suffix
        clean_chunklist = []
        chunklist = requests.get(chunklist_url).text.split("\n")
        for chunk in chunklist:
            if ".ts" in chunk:
                clean_chunklist.append(chunk)
        return clean_chunklist

    def obtain_data(self):
        return {
            "title": self.title,
            "chunklist": self.chunklist,
            "base_url": self.base_url,
        }
