# Power Automate: Jira Notifications to Teams with @Mention

This guide walks through setting up a Power Automate flow that receives a webhook from the Jira notification bot and posts a message to Microsoft Teams with an @mention of the target user.

## Overview

```
Jira  ->  Bot (main.py)  ->  Power Automate webhook  ->  Teams message (@mention)
```

The bot sends JSON with three fields to the flow:

| Field | Content | Example |
|---|---|---|
| `email` | Email of the user to mention (can be empty) | `budi@company.com` |
| `prefix` | Text before the mention | `💬` or `📌` or `🆕 New ticket created by` |
| `message` | Text after the mention (HTML format) | ` was mentioned by <b>Ani</b><br>- ...` |

The final Teams message is assembled by the flow as:

```
[prefix] [@mention] [message]
```

Example result:

> 💬 **@Budi** was mentioned by **Ani**
> - QA-123 - Build failed on server
> - Commented at: 03 Dec 2026 10:15
> *please check*

## Prerequisites

- Microsoft 365 account with access to **Power Automate** and **Teams**.
- A **group chat** or **channel** in Teams where messages will be posted.
- Everyone to be mentioned must be a **member** of the chat or channel.
- Jira user email must match exactly the Microsoft 365 account email (UPN), not an alias.
- The bot's `.env` file with `TEAMS_WEBHOOK_URL` and `NOTIFICATION_PLATFORMS=teams`.

## Step 1: Create the Flow

1. Open **https://make.powerautomate.com** and sign in with your work account.
2. Verify the environment in the top-right corner (usually Default).
3. Click **Create** in the left menu.
4. Select **Automated cloud flow**.
5. Enter a **Flow name**, e.g. `Jira Notifications to Teams`.
6. In the trigger search box, type `Teams webhook`.
7. Select **When a Teams webhook request is received**.
8. Click **Create**.

## Step 2: Configure the Trigger

1. **Who can trigger the flow?** select **Anyone**.
   - This lets the Python bot call the URL without signing in.
2. The **HTTP POST URL** field is empty at first. It appears after you save the flow (Step 7).

> The trigger has no JSON schema box. This is normal. Read data directly with expressions like `triggerBody()?['field_name']`.

## Step 3: Add Condition (Check for Empty Email)

**Why?** On new tickets, Jira sometimes hides the reporter's email. In that case the bot sends an empty `email`. If the flow still tries to create a mention from an empty email, the flow will **fail**. So we split into two paths:

- **Email empty**: send message without mention.
- **Email present**: send message with mention.

### Steps

1. Click **+** below the trigger, then **Add an action**.
2. Search for `Condition`, select **Condition** (Control category).
3. Click the left box (**Choose a value**). Open the **Expression** tab (fx icon), type:

   ```
   empty(triggerBody()?['email'])
   ```

   Click **Add** (or **OK**).
4. In the middle box, select operator **is equal to**.
5. Click the right box, open the **Expression** tab (fx), type:

   ```
   true
   ```

   Click **Add**.

The condition reads: *"is email empty equal to true?"*. The **Yes** branch is used when email is empty; the **No** branch when email exists.

> If the right box cannot accept expression `true`: click the three dots (...) on the condition, select **Edit in advanced mode**, then enter:
> ```
> @equals(empty(triggerBody()?['email']), true)
> ```

## Step 4: Yes Branch — Message Without Mention

This is for empty email. The message is just `prefix` + `message`.

1. Inside the **Yes** box, click **Add an action**.
2. Search for `Post message in a chat or channel`, select the Microsoft Teams logo.
3. Fill in:

   | Setting | Value |
   |---|---|
   | **Post as** | Flow bot |
   | **Post in** | Group chat (or Channel) |
   | **Group chat** | Select from dropdown (do not type manually) |

   If you choose **Channel**, **Team** and **Channel** dropdowns appear. Select both from dropdown.

4. Fill **Message**:

   1. Click inside the **Message** box. An **fx** (Expression) popup appears.
   2. Click **fx**, type `triggerBody()?['prefix']`, click **Add**. A purple chip appears.
   3. Type **one space**.
   4. Click **fx** again, type `triggerBody()?['message']`, click **Add**.

   The final Message contains two chips with one space between:

   ```
   [prefix]  [message]
   ```

> To verify chips are correct: expression chips are purple with an **fx** icon. If you see plain text `triggerBody()?['prefix']`, it was typed as text, not via the Expression tab. Delete and redo via the **fx** tab. This is a common cause of flow **Failure**.

## Step 5: No Branch — Message With Mention

This is for present email, the most common path.

### 5.1 Action: Get an @mention Token for a User

1. Inside the **No** box, click **Add an action**.
2. Search for `Get an @mention token for a user`, select the Microsoft Teams logo.
3. Click the **User** box, open the **Expression** tab (fx), type:

   ```
   triggerBody()?['email']
   ```

   Click **Add**. The User box must show a **purple fx chip**.

### 5.2 Action: Post Message in a Chat or Channel

1. Below the mention token action (still inside **No**), click **Add an action**.
2. Select **Post message in a chat or channel** (Teams logo).
3. Fill **Post as**, **Post in**, and **Group chat** the same as Step 4.
4. Fill **Message** in this order:

   1. Expression chip `triggerBody()?['prefix']` (via **fx**)
   2. One space
   3. **atMention** chip from dynamic content. Open the **Dynamic content** tab, find **Get an @mention token for a user**, click **atMention**. Do not type manually.
   4. Expression chip `triggerBody()?['message']` (via **fx**)

   Result:

   ```
   [prefix]  [atMention]  [message]
   ```

   If the atMention chip shows `@mention` with the Teams logo, it is correct.

### Final Flow Diagram

```
When a Teams webhook request is received
        |
   Condition: empty(email) = true ?
     /                        \
   Yes                        No
    |                          |
 Post message                Get an @mention token (email)
 [prefix] [message]              |
                              Post message
                              [prefix] [atMention] [message]
```

## Step 6: Save and Copy URL

1. Click **Save** in the top-right.
2. Wait until the flow is saved.
3. Click the trigger **When a Teams webhook request is received** at the top.
4. The **HTTP POST URL** is now filled. Click the copy icon next to it.

> Treat this URL like a password. Anyone with the URL can trigger the flow (because it is set to **Anyone**). Do not share it in public chat or upload it to GitHub.

## Step 7: Add URL to Bot (.env)

1. Open the bot folder (where `main.py` and `.env` live).
2. Open `.env` with a text editor.
3. Set or edit these lines (replace with your own values):

   ```
   TEAMS_WEBHOOK_URL=PASTE_THE_COPIED_URL_HERE
   NOTIFICATION_PLATFORMS=teams
   ```

   - To send to multiple destinations at once, separate with commas, e.g. `discord,teams`.
   - Do not add quotes around the URL, and do not add spaces around `=`.
4. Save the file.

## Step 8: Test with PowerShell

Test from PowerShell **before** running the bot, so problems are easier to isolate.

### Test 1: Message with mention (No branch)

```powershell
$url = "PASTE_WEBHOOK_URL"

$body = @{
    email   = "budi@company.com"
    prefix  = "💬"
    message = " was mentioned by <b>Ani</b><br>- <a href=""https://contoh.atlassian.net/browse/QA-123"">QA-123</a> - Build failed on server<br>- Commented at: 03 Dec 2026 10:15<br><i>please check</i>"
} | ConvertTo-Json

$bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
Invoke-RestMethod -Uri $url -Method Post -Body $bytes -ContentType "application/json; charset=utf-8"
```

Expected in Teams: a message with emoji 💬, Budi's name in blue (mention), **Ani** bold, clickable `QA-123` link, and italic comment.

### Test 2: Without email (Yes branch)

```powershell
$body = @{
    email   = ""
    prefix  = "🆕 New ticket created by Reporter Anonymous"
    message = "<br>- <a href=""https://contoh.atlassian.net/browse/QA-124"">QA-124</a> - Test ticket without email<br>- 03 Dec 2026 10:20"
} | ConvertTo-Json

$bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
Invoke-RestMethod -Uri $url -Method Post -Body $bytes -ContentType "application/json; charset=utf-8"
```

Expected: message appears without mention.

### Test 3: Assignment

```powershell
$body = @{
    email   = "budi@company.com"
    prefix  = "📌"
    message = " assigned to<br>- <a href=""https://contoh.atlassian.net/browse/QA-125"">QA-125</a> - Fix login<br>- Assigned at: 03 Dec 2026 10:30"
} | ConvertTo-Json

$bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
Invoke-RestMethod -Uri $url -Method Post -Body $bytes -ContentType "application/json; charset=utf-8"
```

### Reading the Result

- Command completes without error (or status 202) means the flow **was triggered**.
- Actual result: check Teams and **Run history** (see below).
- Teams message may be delayed a few seconds.

## Step 9: Run the Bot

1. Double-click `jira bot.bat` (it enters the script folder and runs `python main.py`).
2. In the black window, look for:
   - `📣 Platform notifikasi aktif: ... Teams` (Teams is active)
   - `✅ Notifikasi '...' dikirim ke Teams & dicache.` (success)
3. Check the result in Teams.

### Cache Note

The bot saves sent notifications in `teams_cache.json` so they are not sent twice. This means:

- Tickets or comments already sent (with the old format) will not be re-sent.
- To re-test with the same data, delete `teams_cache.json` (or remove specific entries), then run the bot again. Be careful: this can re-send many old notifications (the bot checks data up to 14 days back on first run).

## Step 10: If It Fails

### Check Run History

1. Open **https://make.powerautomate.com**.
2. Click **My flows** in the left menu, then your flow name.
3. Under **28-day run history**, click the run with status **Failed**.
4. Find the action with a **red X**.
5. Click it, view **Error** and **Inputs**.

### Check Inputs

- On **Get an @mention token**: is **User** the correct email? If it shows `triggerBody()?['email']` as plain text, it was typed as text, not as an expression.
- On **Post message**: does **Message** contain the correct text, not empty?

### Check Trigger Data

Click the top trigger in run history, view **Outputs**, section **Body**. You will see the exact data sent by the bot (`email`, `prefix`, `message`).

## Troubleshooting Table

| Symptom | Likely Cause | Solution |
|---|---|---|
| Failed on **Get an @mention token** | Expression typed as plain text | Clear the User box, re-enter via **Expression (fx)** tab |
| Failed on **Get an @mention token**, `UserNotFound` | Email does not match Microsoft 365 account | Use the exact M365 login email (UPN), not an alias |
| Failed on **Post message**, `Forbidden` or `Bot is not part of the conversation roster` | Flow bot is not a member of the chat or team | Use **Group chat**, or change **Post as** to **User** |
| Message sent but mention is not blue | Mentioned user is not a chat/channel member | Add the user to the chat or channel |
| Empty message text | Field name mismatch, or chip wrong | Check **Outputs > Body** trigger, confirm `prefix` and `message` fields exist |
| HTML tags show literally (`<b>`, `<br>`) | Message treated as plain text | Let us know; we can change how the flow assembles the message |
| Error 400 from PowerShell or bot | Invalid JSON | Check quotes, commas, and `=` in PowerShell |
| Error 401 or 403 | Trigger "Who can trigger" is not **Anyone** | Change to **Anyone**, save again |
| Error 404 | Webhook URL wrong or truncated | Copy the URL again from the trigger |
| Bot sends nothing to Teams | `NOTIFICATION_PLATFORMS` does not include `teams`, or URL empty | Check `.env` |
| Bot writes `skip kirim` | `TEAMS_WEBHOOK_URL` not filled | Fill it in `.env`, save, restart bot |
| Old notifications do not appear | Already recorded in `teams_cache.json` | Remove entries from cache to re-test |
| Flow suddenly stops or does not run | Flow is **Off** or license issue | In **My flows**, confirm flow status is **On** |

## Security Tips

- **Do not share the webhook URL.** If it leaks, recreate it (delete the trigger, add it again, save) or create a new flow.
- **Do not upload `.env`** to GitHub or send it to others, as it contains the Jira token and webhook URL.
- **Sending to multiple chats or channels:** copy the flow, change the Post message destination, and use a different URL in the bot. Or add a `target` field to the payload and add another Condition.
- **Line breaks in messages:** use `<br>`. The `\n` character does not create a new line.
- **Bold and italic text:** use `<b>text</b>` and `<i>text</i>`.
- **Mentioning more than one person:** each person needs one **Get an @mention token** action. The bot currently sends one notification per mentioned person, so each person gets a separate message.
- **Usage limits:** each notification triggers one flow run. If notifications are very frequent, watch your organization's Power Automate run limits.
- **Backup:** before making major flow changes, use **Save As** or **Export** to keep a safe copy.
