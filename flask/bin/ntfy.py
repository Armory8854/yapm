import requests

TOPIC = "yapm"
# A podcast can release a whole season at once
MAX_LISTED = 10

# Notifications are optional, so a missing ntfy server must never break downloads
def ntfyMessage(ntfy_url, message, title="YAPM"):
    if not ntfy_url:
        return
    try:
        # Sent as JSON, because titles in a header can't have every character
        response = requests.post(ntfy_url, json={"topic": TOPIC, "title": title, "message": message}, timeout=10)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"Could not send notification: {e}")

## One message for each podcast, however many episodes it has
def ntfyNewEpisodes(ntfy_url, podcast_title, episode_titles):
    count = len(episode_titles)
    title = f"New episode: {podcast_title}" if count == 1 else f"{count} new episodes: {podcast_title}"
    lines = episode_titles if count == 1 else [f"• {name}" for name in episode_titles[:MAX_LISTED]]
    if count > MAX_LISTED:
        lines.append(f"and {count - MAX_LISTED} more")
    ntfyMessage(ntfy_url, "\n".join(lines), title)

def ntfyEpisodeMissing(ntfy_url, podcast_title, episode_title):
    message = str(f"Not available: {podcast_title} - {episode_title}. The podcast may have taken it down")
    ntfyMessage(ntfy_url, message)

def ntfyDownloadFailed(ntfy_url, podcast_title, episode_title):
    message = str(f"Download failed: {podcast_title} - {episode_title}. Check logs!")
    ntfyMessage(ntfy_url, message)
