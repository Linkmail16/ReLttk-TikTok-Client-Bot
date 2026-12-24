def _left(seconds):
    hours, minutes = seconds // 3600, seconds % 3600 // 60
    return f"{hours} h {minutes} min" if hours else f"{minutes} min" if minutes else "less than a minute"


async def on_message(bot, msg):
    if msg["text"].strip().lower() != "/streak":
        return
    await bot.get_streaks()
    s = bot.get_streak(msg["conv_id"])
    if not s or s["status"] == "lost":
        text = "there is no streak in this chat"
    elif s["status"] == "lit":
        text = f"🔥 {s['days']} days, today is done"
        if s["deadline"]:
            text += f"\n{_left(s['seconds_left'])} left to keep it going"
    else:
        text = f"🩶 {s['days']} days, but nobody has kept it today\n{_left(s['seconds_left'])} left before it's lost"
    await bot.send_message(text=text, msg=msg, whisper=True)
