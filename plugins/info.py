async def on_message(bot, msg):
    if msg["text"].strip().lower() != "/info":
        return

    user = await bot.get_user(msg["sender_id"])
    if not user:
        await bot.send_message(text="couldn't get your profile", msg=msg, whisper=True)
        return

    follow  = "following" if user.get("follow_status") == 2 else "not following"
    follows = "follows you" if user.get("follower_status") == 1 else "doesn't follow you"

    text = (
        f"@{user.get('unique_id', '')}\n"
        f"Name: {user.get('nick_name', '')}\n"
        f"ID: {msg['sender_id']}\n"
        f"{follow} · {follows}"
    )
    await bot.send_message(text=text, msg=msg, whisper=True)
