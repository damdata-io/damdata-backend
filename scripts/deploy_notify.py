#!/usr/bin/env python3
"""
CI/CD Deployment Notification Dispatcher for DamData Backend.
Dispatches real-time rich deployment status cards to Slack and Discord.
"""

import json
import os
import time
import urllib.request


def send_deployment_notifications() -> None:
    job_status = os.environ.get("JOB_STATUS", "success")
    branch_name = os.environ.get("BRANCH_NAME", "main")
    repo_name = os.environ.get("REPO_NAME", "damdata-io/damdata")
    commit_id = os.environ.get("COMMIT_ID", "")
    commit_msg = os.environ.get("COMMIT_MSG", "")
    commit_url = os.environ.get("COMMIT_URL", "")
    author_name = os.environ.get("AUTHOR_NAME", "damdata-team")
    run_url = os.environ.get("RUN_URL", "")

    is_main = branch_name == "main"
    env_label = "Production" if is_main else "Development / Staging"

    slack_webhook = (
        os.environ.get("SLACK_WEBHOOK_PROD")
        if is_main
        else (os.environ.get("SLACK_WEBHOOK_DEV") or os.environ.get("SLACK_WEBHOOK_PROD"))
    )
    discord_webhook = (
        os.environ.get("DISCORD_WEBHOOK_PROD")
        if is_main
        else (os.environ.get("DISCORD_WEBHOOK_DEV") or os.environ.get("DISCORD_WEBHOOK_PROD"))
    )

    if not slack_webhook and not discord_webhook:
        print("⚠️ [Warning] Neither Slack nor Discord webhook URL configured. Skipping deployment notifications.")
        return

    short_sha = commit_id[:7] if commit_id else "latest"
    clean_msg = commit_msg.splitlines()[0] if commit_msg else "Automated deployment dispatch"
    if not commit_url and commit_id:
        commit_url = f"https://github.com/{repo_name}/commit/{commit_id}"
    repo_url = f"https://github.com/{repo_name}"

    is_success = job_status == "success"
    if is_success:
        title = f"🚀 Backend Deployed to Hetzner VPS ({env_label})"
        status_badge_slack = "✅ `Deployed Successfully`"
        status_badge_discord = "✅ `Deployed Successfully`"
        slack_color = "#10B981"
        discord_color = 65450  # #00FFAA
    else:
        title = f"❌ Backend Deployment FAILED ({env_label})"
        status_badge_slack = "🚨 `Deployment Failed`"
        status_badge_discord = "🚨 `Deployment Failed`"
        slack_color = "#EF4444"
        discord_color = 15548997  # #ED4245

    # 1. Dispatch Slack notification
    if slack_webhook:
        slack_payload = {
            "text": f"{title}: {clean_msg}",
            "attachments": [
                {
                    "color": slack_color,
                    "title": title,
                    "title_link": run_url or repo_url,
                    "text": f"*{clean_msg}*\n\n🔗 <{commit_url}|View Commit ({short_sha})> • <{run_url}|View Run Logs>",
                    "fields": [
                        {"title": "Environment", "value": f"`{env_label}`", "short": True},
                        {"title": "Branch", "value": f"`{branch_name}`", "short": True},
                        {"title": "Author", "value": author_name, "short": True},
                        {"title": "Repository", "value": f"<{repo_url}|{repo_name}>", "short": True},
                        {"title": "Target Platform", "value": "`Hetzner VPS • Docker Compose`", "short": True},
                        {"title": "Status", "value": status_badge_slack, "short": True},
                    ],
                    "footer": "DamData CI/CD • Backend Engine",
                    "ts": int(time.time()),
                }
            ],
        }
        try:
            if not slack_webhook.startswith(("https://", "http://")):
                raise ValueError("Invalid Slack webhook URL protocol")
            req = urllib.request.Request(
                slack_webhook,
                data=json.dumps(slack_payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "DamData-Deploy-Bot/1.0"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:  # nosec B310
                print(f"📡 Slack Notification Sent! Status: {resp.status}")
        except Exception as e:
            print(f"❌ Failed to send Slack notification: {e}")
    else:
        print(f"ℹ️ No Slack webhook configured for {env_label} (SLACK_WEBHOOK_PROD/SLACK_WEBHOOK). Skipping Slack.")

    # 2. Dispatch Discord notification
    if discord_webhook:
        discord_payload = {
            "username": "DamData Deploy Bot",
            "embeds": [
                {
                    "title": title,
                    "description": f"**{clean_msg}**\n\n🔗 [View Commit ({short_sha})]({commit_url}) • [View Run Logs]({run_url})",
                    "color": discord_color,
                    "fields": [
                        {"name": "Environment", "value": f"`{env_label}`", "inline": True},
                        {"name": "Branch", "value": f"`{branch_name}`", "inline": True},
                        {"name": "Author", "value": author_name, "inline": True},
                        {"name": "Repository", "value": f"[`{repo_name}`]({repo_url})", "inline": True},
                        {"name": "Target Platform", "value": "`Hetzner VPS • Docker Compose`", "inline": True},
                        {"name": "Status", "value": status_badge_discord, "inline": True},
                    ],
                    "footer": {"text": "DamData CI/CD • Backend Engine"},
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            ],
        }
        try:
            if not discord_webhook.startswith(("https://", "http://")):
                raise ValueError("Invalid Discord webhook URL protocol")
            req = urllib.request.Request(
                discord_webhook,
                data=json.dumps(discord_payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "DamData-Deploy-Bot/1.0"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:  # nosec B310
                print(f"📡 Discord Notification Sent! Status: {resp.status}")
        except Exception as e:
            print(f"❌ Failed to send Discord notification: {e}")
    else:
        print(
            f"ℹ️ No Discord webhook configured for {env_label} (DISCORD_WEBHOOK_PROD/DISCORD_WEBHOOK). Skipping Discord."
        )


if __name__ == "__main__":
    send_deployment_notifications()
