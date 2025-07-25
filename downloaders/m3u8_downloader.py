from multiprocessing.pool import ThreadPool
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
import requests
import re
import os
import shutil
import time
from pathvalidate._filename import sanitize_filename

def download_process(link, max_retries=3):
    if not os.path.exists('download_parts'):
        os.makedirs('download_parts')
    filename = re.split("/", link)[-1]
    
    for attempt in range(max_retries):
        try:
            with open("download_parts/" + filename, 'wb') as f:
                file = requests.get(link, verify=False, timeout=30)
                print("DOWNLOADING FILE {} (attempt {})".format(link, attempt + 1))
                if file.status_code == 200:
                    f.write(file.content)
                    print("SUCCESS: {}".format(filename))
                    return True
                else:
                    print("FAILED: {} - Status code: {} (attempt {})".format(filename, file.status_code, attempt + 1))
                    if attempt < max_retries - 1:
                        time.sleep(2)  # Wait before retry
        except Exception as e:
            print("ERROR downloading {} (attempt {}): {}".format(filename, attempt + 1, str(e)))
            if attempt < max_retries - 1:
                time.sleep(2)  # Wait before retry
    
    print("FINAL FAILURE: {} after {} attempts".format(filename, max_retries))
    return False

def clean_junk():
    shutil.rmtree("download_parts")

class Downloader():
    def __init__(self, data):
        self.title = data["title"]
        self.base_url = data["base_url"]
        self.chunklist = data["chunklist"]
        self.download_list = self.generate_download_list()


    def generate_download_list(self):
        download_list = []
        for chunk in self.chunklist:
            download_list.append(self.base_url + chunk)
        return download_list



    def download(self):
        # stream_url = stream_data["stream_url"]
        # base_url = stream_data["base_url"]
        # chunklist = stream_data["chunklist"]
        # create_parts_txt(chunklist)
        print("DOWNLOADING:{}".format(self.title))
        pool = ThreadPool(5)
        results = pool.map(download_process, self.download_list)
        pool.close()
        pool.join()  # waiting for the downloads to complete
        
        # Create a new parts file with only successfully downloaded files
        successful_chunks = []
        failed_chunks = []
        
        for i, result in enumerate(results):
            if result:
                successful_chunks.append(self.chunklist[i])
            else:
                failed_chunks.append(self.chunklist[i])
        
        print("Download Summary:")
        print("  Successful: {}/{}".format(len(successful_chunks), len(self.chunklist)))
        print("  Failed: {}/{}".format(len(failed_chunks), len(self.chunklist)))
        
        if failed_chunks:
            print("Failed chunks:")
            for failed in failed_chunks:
                print("  - {}".format(failed))
        
        if successful_chunks:
            # Create new parts file with only successful downloads
            with open("download_parts/parts", 'w+') as file:
                for chunk in successful_chunks:
                    file.write("file {}\n".format(chunk))
            file.close()
            print("Created parts file with {} successful chunks".format(len(successful_chunks)))
            
            # Run ffmpeg with the successful chunks
            ffmpeg_result = os.system(('ffmpeg -f concat -safe 0 -i download_parts/parts -acodec copy -vcodec copy "{}//{}.mp4"'.format(os.getcwd(), sanitize_filename(self.title))))
            
            if ffmpeg_result == 0:
                print("FFmpeg completed successfully!")
                clean_junk()
            else:
                print("FFmpeg failed with exit code: {}".format(ffmpeg_result))
                print("Downloaded files preserved in 'download_parts' directory for manual investigation")
                print("You can try manual ffmpeg command:")
                print("ffmpeg -f concat -safe 0 -i download_parts/parts -acodec copy -vcodec copy output_video.mp4")
        else:
            print("ERROR: No files were successfully downloaded!")
            clean_junk()



