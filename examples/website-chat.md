# Local website chat demo

1. Open Nudg on `http://whatsdesk.localhost:8002/nudg`. Under **Channels → Website Live Chat**, create a widget, add `localhost` to **Allowed domains**, and leave the public-pages checkbox off.
2. In **Continue on WhatsApp**, select an active number in the same company. The account needs a display phone number from Meta.
3. In **Automation → Set up bot**, select that same number and enable the bot. In **Keywords**, create an enabled **Exact** match for `Hi`. Set the reply to `Thanks for contacting our demo!`.
4. From the Nudg repository, serve the example locally with `python3 -m http.server --bind 127.0.0.1 -d examples 4195`. Open `http://localhost:4195/website-chat.html?token=YOUR_WEBSITE_TOKEN` with the public widget token from the embed script. For `skilldzire.localhost:8002`, append `&site=skilldzire` and use that site’s widget token.

Send one website message first and reply from the website thread in Inbox. Then select **Continue on WhatsApp**. WhatsApp opens with `Hi` filled in. Send it from a permitted test phone to test the keyword reply. Website messages and WhatsApp messages stay in their own threads. Live WhatsApp delivery requires a valid Meta test token, signing secret, webhook subscription, and an approved test recipient.
