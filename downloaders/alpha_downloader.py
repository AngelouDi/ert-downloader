import json
import os
import re
import sys
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


class AlphaDownloader:
    def __init__(self, url):
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        self.url = url
        self.html = self._fetch_html(self.url)
        self.soup = BeautifulSoup(self.html, "html.parser")
        self.download_url = self.obtain_download_url()
        self.title = None
        self.selected_episodes = []

        if self.download_url:
            self.title = self.obtain_title()
        else:
            episodes = self._collect_episodes(self.url, self.soup)
            if not episodes:
                raise ValueError(
                    "No downloadable video or episodes found at: {}".format(self.url)
                )
            self.selected_episodes = self.select_episodes(episodes)
            if len(self.selected_episodes) == 1:
                _, ep_url = self.selected_episodes[0]
                self.url = ep_url
                self.html = self._fetch_html(ep_url)
                self.soup = BeautifulSoup(self.html, "html.parser")
                self.title = self.obtain_title()
                self.download_url = self.obtain_download_url()
                if not self.download_url:
                    raise ValueError(
                        "No downloadable video found on episode page: {}".format(ep_url)
                    )
                self.selected_episodes = []

    def _fetch_html(self, url):
        response = self.session.get(url, timeout=30)
        response.raise_for_status()
        return response.text

    def _sanitize_title(self, title):
        title = re.sub(r"\s*\|\s*AlphaTV\s*$", "", title, flags=re.IGNORECASE)
        title = re.sub(r"^VOD:\s*", "", title, flags=re.IGNORECASE)
        title = title.replace(": ", " - ")
        title = re.sub(r'[<>:"/\\|?*]', "-", title)
        title = re.sub(r"\s+", " ", title).strip(" .")
        return title or "alphatv_video"

    def obtain_title(self, soup=None):
        soup = soup or self.soup

        title_tag = soup.find("title")
        if title_tag and title_tag.get_text(strip=True):
            return self._sanitize_title(title_tag.get_text(strip=True))

        player = soup.find(attrs={"data-video-title": True})
        if player and player.get("data-video-title"):
            return self._sanitize_title(player["data-video-title"])

        h1 = soup.find("h1")
        if h1 and h1.get_text(strip=True):
            return self._sanitize_title(h1.get_text(strip=True))

        return "alphatv_video"

    def obtain_download_url(self, soup=None):
        soup = soup or self.soup

        player = soup.find(attrs={"data-video-url": True})
        if player and player.get("data-video-url"):
            return player["data-video-url"].strip()

        for script in soup.find_all("script", type="application/ld+json"):
            if not script.string:
                continue
            try:
                data = json.loads(script.string)
            except (ValueError, TypeError):
                continue

            nodes = data.get("@graph", [data]) if isinstance(data, dict) else []
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                for key in ("contentUrl", "embedUrl"):
                    candidate = node.get(key)
                    if isinstance(candidate, str) and candidate.startswith("http"):
                        if ".mp4" in candidate or ".m3u8" in candidate:
                            return candidate.strip()

        return None

    def _find_episodes_archive_url(self, page_url, soup):
        parsed = urlparse(page_url)
        if "/episodes" in parsed.path:
            return None

        base_path = parsed.path.rstrip("/") + "/episodes/"
        for link in soup.find_all("a", href=True):
            full_url = urljoin(page_url, link["href"])
            if urlparse(full_url).path.rstrip("/") + "/" == base_path:
                return full_url

        return None

    def _extract_episodes_from_page(self, page_url, soup):
        container = soup.find("main") or soup
        episodes = []
        seen = set()

        for link in container.find_all("a", href=True):
            full_url = urljoin(page_url, link["href"])
            if "/episode/" not in urlparse(full_url).path:
                continue
            if full_url in seen:
                continue
            seen.add(full_url)

            title = (link.get("title") or link.get_text(strip=True) or full_url).strip()
            episodes.append((title, full_url))

        return episodes

    def _collect_episodes(self, start_url, start_soup):
        archive_url = self._find_episodes_archive_url(start_url, start_soup)
        if archive_url:
            current_url = archive_url
            current_soup = BeautifulSoup(self._fetch_html(archive_url), "html.parser")
        else:
            current_url = start_url
            current_soup = start_soup

        episodes = []
        seen_urls = set()
        visited_pages = set()

        while current_url and current_url not in visited_pages:
            visited_pages.add(current_url)

            for title, ep_url in self._extract_episodes_from_page(current_url, current_soup):
                if ep_url not in seen_urls:
                    seen_urls.add(ep_url)
                    episodes.append((title, ep_url))

            next_link = current_soup.find("a", class_="next")
            if next_link and next_link.get("href"):
                next_url = urljoin(current_url, next_link["href"])
                if next_url not in visited_pages:
                    current_url = next_url
                    current_soup = BeautifulSoup(self._fetch_html(next_url), "html.parser")
                    continue
            break

        return episodes

    def _parse_selection(self, raw_input, count):
        text = raw_input.strip().lower()
        if text == "all":
            return list(range(count))

        indices = []
        seen = set()
        for part in text.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                bounds = part.split("-", 1)
                start, end = int(bounds[0].strip()), int(bounds[1].strip())
                if start < 0 or end >= count or start > end:
                    raise ValueError("Range out of bounds")
                for idx in range(start, end + 1):
                    if idx not in seen:
                        seen.add(idx)
                        indices.append(idx)
            else:
                idx = int(part)
                if idx < 0 or idx >= count:
                    raise ValueError("Index out of bounds")
                if idx not in seen:
                    seen.add(idx)
                    indices.append(idx)

        if not indices:
            raise ValueError("Empty selection")
        return indices

    def _get_output_filename(self, title):
        return "{}.mp4".format(title)

    def _is_file_downloaded(self, filename, expected_size=None):
        if not os.path.isfile(filename):
            return False
        existing_size = os.path.getsize(filename)
        if existing_size <= 0:
            return False
        if expected_size is not None and expected_size > 0:
            return existing_size == expected_size
        return True

    def _get_remote_size(self, download_url):
        try:
            response = self.session.head(
                download_url, allow_redirects=True, timeout=30
            )
            if response.ok and response.headers.get("content-length"):
                size = int(response.headers["content-length"])
                return size if size > 0 else None
        except (requests.RequestException, ValueError):
            pass
        return None

    def select_episodes(self, episodes):
        for idx, (title, _) in enumerate(episodes):
            filename = self._get_output_filename(self._sanitize_title(title))
            status = " [downloaded]" if self._is_file_downloaded(filename) else ""
            print("[{}] {}{}".format(idx, title, status))

        while True:
            raw = input(
                "\nΔιαλέξτε Επεισόδιο | Select Episode "
                "(e.g. 0, 0-3, 0,2,5, or 'all'): "
            )
            try:
                indices = self._parse_selection(raw, len(episodes))
                return [episodes[i] for i in indices]
            except ValueError:
                print("Μη έγκυρη επιλογή | Invalid selection. Try again.")

    def _download_file(self, title, download_url):
        filename = self._get_output_filename(title)

        remote_size = None
        if self._is_file_downloaded(filename):
            existing_size = os.path.getsize(filename)
            remote_size = self._get_remote_size(download_url)
            if remote_size is not None:
                if existing_size == remote_size:
                    print("Already downloaded, skipping: {}".format(filename))
                    return
                print(
                    "Incomplete file found ({:.2f}/{:.2f} MB), re-downloading: {}".format(
                        existing_size / (1024 * 1024),
                        remote_size / (1024 * 1024),
                        filename,
                    )
                )

        with self.session.get(download_url, stream=True, timeout=30) as response:
            response.raise_for_status()
            total_size_in_bytes = int(response.headers.get("content-length", 0))
            total_mb = total_size_in_bytes / (1024 * 1024)

            if remote_size is None and self._is_file_downloaded(filename):
                existing_size = os.path.getsize(filename)
                if total_size_in_bytes == 0 or existing_size == total_size_in_bytes:
                    print("Already downloaded, skipping: {}".format(filename))
                    return
                print(
                    "Incomplete file found ({:.2f}/{:.2f} MB), re-downloading: {}".format(
                        existing_size / (1024 * 1024), total_mb, filename
                    )
                )

            print(title)
            print("Total Size: {:.2f} MB".format(total_mb))

            block_size = 64 * 1024
            downloaded = 0
            part_filename = "{}.part".format(filename)
            try:
                with open(part_filename, "wb") as file:
                    for data in response.iter_content(block_size):
                        if not data:
                            continue
                        file.write(data)
                        downloaded += len(data)
                        downloaded_mb = downloaded / (1024 * 1024)
                        if total_size_in_bytes:
                            sys.stdout.write(
                                "\rDownloaded {:.2f}/{:.2f} MB".format(
                                    downloaded_mb, total_mb
                                )
                            )
                        else:
                            sys.stdout.write(
                                "\rDownloaded {:.2f} MB".format(downloaded_mb)
                            )
                        sys.stdout.flush()
                os.replace(part_filename, filename)
            except BaseException:
                if os.path.exists(part_filename):
                    os.remove(part_filename)
                raise
            print("\nSaved: {}".format(filename))

    def download(self):
        if self.selected_episodes:
            for _, ep_url in self.selected_episodes:
                html = self._fetch_html(ep_url)
                soup = BeautifulSoup(html, "html.parser")
                title = self.obtain_title(soup)
                download_url = self.obtain_download_url(soup)
                if not download_url:
                    print("Skipping (no video URL found): {}".format(ep_url))
                    continue
                self._download_file(title, download_url)
        else:
            self._download_file(self.title, self.download_url)
