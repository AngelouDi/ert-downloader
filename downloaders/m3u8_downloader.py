import os
import re
import shutil
from multiprocessing.pool import ThreadPool

import requests
import urllib3
from pathvalidate import sanitize_filename

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def download_process(link):
    """
    Download one of the media files, that will be later concatenated to form the
    final media file. If the file exists, skip it.
    :param link:
    :type link:
    :return:
    :rtype:
    """

    if not os.path.exists("download_parts"):
        os.makedirs("download_parts")
    filename = re.split("/", link)[-1]
    file_path = os.path.join("download_parts", filename)
    # if the file already exists and is valid, skip it.
    if not os.path.exists(file_path):
        with open("download_parts/" + filename, "wb") as f:
            try:
                file = requests.get(link, verify=False)
            except requests.exceptions.RequestException as request_exception:
                raise SystemExit(request_exception)
            print("DOWNLOADING FILE {}".format(link))
            f.write(file.content)


def clean_junk():
    shutil.rmtree("download_parts", ignore_errors=True)


class Downloader:
    def __init__(self, data):
        self.title = data["title"]
        self.base_url = data["base_url"]
        self.chunklist = data["chunklist"]
        self.download_list = self.generate_download_list()
        self.create_parts_txt()

    def generate_download_list(self):
        download_list = []
        for chunk in self.chunklist:
            download_list.append(self.base_url + chunk)
        return download_list

    def create_parts_txt(self):
        if not os.path.exists("download_parts"):
            os.makedirs("download_parts")
        with open("download_parts/parts", "w+") as file:
            for chunk in self.chunklist:
                file.write("file {}\n".format(chunk))
        file.close()

    def download(self):
        print("DOWNLOADING:{}".format(self.title))
        pool = ThreadPool(5)
        pool.map(download_process, self.download_list)
        pool.close()
        pool.join()  # waiting for the downloads to complete
        os.system(
            (
                f"ffmpeg "
                f"-f concat "
                f"-safe 0 "
                f"-i download_parts/parts "
                f"-fflags +genpts "
                f"-acodec copy "
                f"-vcodec copy "
                f'"{os.getcwd()}//{sanitize_filename(self.title)}.mp4"'
            )
        )
        clean_junk()
