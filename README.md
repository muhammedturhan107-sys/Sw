# Crayz Store Telegram Bot

Telegram bot for community-submitted game content, manual admin review, and publication to the configured Telegram channel.

## Features
- User submission flow: game, title, description, URL, optional public access key.
- Password-authenticated `/adminpanel` in private chat.
- Pending queue with approve/reject buttons.
- Approved posts are published to `@CrXzySTOREnumberone`.
- PostgreSQL persistence, user statistics, broadcast announcements.
- Admin password is read only from `ADMIN_PASSWORD`; never commit secrets.

## Environment variables
- `BOT_TOKEN`: token from @BotFather.
- `ADMIN_PASSWORD`: strong, unique admin password.
- `CHANNEL_ID`: `@CrXzySTOREnumberone` (bot must be a channel administrator with permission to post messages).
- `DATABASE_URL`: Render PostgreSQL internal connection string.

## Render deployment
The `render.yaml` Blueprint creates a Python Background Worker and a PostgreSQL database in Frankfurt. The current plan declarations (`starter` worker and `basic-256mb` database) are paid resources; review the estimated cost in Render before applying. Do not apply it until the price is acceptable.

1. Push this repository to GitHub.
2. Open Render and create a Blueprint from this repository.
3. Set `BOT_TOKEN` and `ADMIN_PASSWORD` as secret environment values.
4. Review the worker and database plan/cost, then apply.
5. Add the bot as an administrator to `@CrXzySTOREnumberone` with permission to post messages.
6. Open the bot in Telegram, send `/start`, then `/adminpanel` and enter the admin password.

## Safety
Only submit content you have the right to share. Do not submit malware, phishing, credential theft, private account passwords, or tools intended to compromise accounts or devices. Admin approval is a review step, not a guarantee that external files are safe; scan downloads independently.

Admin sessions are held in memory and expire after four hours or when the worker restarts. The admin password is not stored in the database.
