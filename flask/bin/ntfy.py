import requests

# Notifications are optional, so a missing ntfy server must never break downloads
def ntfyMessage(ntfy_url, message):
    topic_url = str(f"{ntfy_url}/yapm")
    try:
        requests.post(topic_url, data=message.encode(encoding='utf-8'), timeout=10)
    except requests.exceptions.RequestException as e:
        print(f"Could not send notification: {e}")

def ntfyDownloadFinished(ntfy_url, podcast_title, episode_title):
    message = str(f"Download finished: {podcast_title} - {episode_title}")
    ntfyMessage(ntfy_url, message)

def ntfyEpisodeMissing(ntfy_url, podcast_title, episode_title):
    message = str(f"Not available: {podcast_title} - {episode_title}. The podcast may have taken it down")
    ntfyMessage(ntfy_url, message)

def ntfyDownloadFailed(ntfy_url, podcast_title, episode_title):
    message = str(f"Download failed: {podcast_title} - {episode_title}. Check logs!")
    ntfyMessage(ntfy_url, message)
