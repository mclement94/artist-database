# Artist Database: setup guide

The Artist Database runs on your own computer. All the information lives in one **shared Google Sheet**, and the images and certificate designs live in a **shared Google Drive folder**. Everyone who uses the app sees the same data:

- When you change something in the app, it is saved straight into the Google Sheet.
- When someone changes the Google Sheet directly, everyone's app shows the change within about 30 seconds (or right away after clicking **↻ Refresh**).

There are two parts:

- **Part A** installs the app on a Mac. Everyone does it, once (about 5 minutes).
- **Part B** connects the app to the Google Sheet. The **owner** does it **once** (about 3 minutes); everyone else just pastes a link.

No Google Cloud account, project or sign-in is needed. The app talks to a small script that lives inside the Sheet.

---

## Part A: install the app (everyone)

Follow **[INSTALL.md](INSTALL.md)**: download the app, drag it to Applications, allow it once in System Settings.

The first time it opens, it shows the page **Connect to the shared Google Sheet** (Part B).

---

## Part B: connect to the Google Sheet

### If someone already set it up

Paste the **connection link** they sent you into the first box on the page and click **Connect**. That's it.

### First time (the Sheet's owner, once)

**B1. Put the Sheet in a shared folder**

1. Open [Google Drive](https://drive.google.com) and create a folder, for example **Artist Database**.
2. Move the Google Sheet into it.
3. Share the **folder** with everyone who should be able to see the data in Google Drive: right-click → **Share** → add their emails → **Editor**. Keep **General access** on **Restricted**.

The app keeps its images and designs in a folder called **Artist Database files**, which it creates inside this folder.

People only need this sharing to open the Sheet in their browser. The app itself works through the connection link.

**B2. Add the connector script to the Sheet**

The setup page in the app shows these same steps, with the code ready to copy:

1. Open the Google Sheet and click **Extensions → Apps Script**.
2. Delete everything in the editor, paste the code from the setup page (**Copy code** button), and click 💾 **Save**.
3. Click **Deploy → New deployment**. Click ⚙️ next to "Select type" and choose **Web app**. Set:
   - **Execute as:** **Me**
   - **Who has access:** **Anyone**

   Then click **Deploy**.
4. Google asks you to **Authorize access**. Choose your account. If it says **"Google hasn't verified this app"**, click **Advanced → Go to … (unsafe)**, then **Allow**. It's your own script, so the warning is expected.
5. Copy the **Web app URL** (it ends with `/exec`), paste it into the second box on the setup page, and click **Connect**.

The app then shows the **connection link**. Send it **privately** (direct message or email) to everyone who installs the app. You can see it again later via **Connect another computer** on the home page.

**What "Anyone" means here.** Google requires this setting so the app can reach the script without a Google login. The script refuses every request that doesn't carry the secret key in the connection link, and it can only touch this Sheet and the *Artist Database files* folder.

Treat the connection link like a password. If it ever leaks: in Apps Script, open **Deploy → Manage deployments**, archive the old deployment, then set up the connector again from the app's setup page. That creates a new key, and you send the new link to everyone.

### Settings (optional)

The installed app keeps its settings in `~/Library/Application Support/ArtistDatabase/settings.env` (when running from the source code: `.env` in the project folder). You can open it with TextEdit:

| Setting | What it does |
|---|---|
| `CONNECTION_LINK` | Filled in by the setup page. Don't share it publicly. |
| `USER_NAME` | Your name in the Sheet's **updated_by** column. If empty, your computer's user name is used. |

Quit the app (⌘Q) and open it again after changing it.

---

## Working with the Google Sheet directly

You can edit the Sheet in Google Sheets as normal. Please follow these rules:

- **Don't change the `id` column.** The app uses it to find each artwork, and Google shows a warning if you try.
- **Don't delete rows.** To remove an artwork, set **`deleted`** to `TRUE` (or use Delete in the app). To bring it back, set it to `FALSE`.
- **Don't rename the column headers.** Moving columns around or sorting rows is fine.
- **Add new artworks in the app** when you can, so their images are uploaded too. A row typed straight into the Sheet also works: the app gives it an ID the next time it loads.
- **`images`** and **`certificate_image`** contain Google Drive file IDs. Leave them alone.
- **`updated_at`** and **`updated_by`** are filled in by the app.
- The hidden **`_meta`** tab holds the app's settings. Don't edit it.

### If two people edit the same artwork

When you save, the app first checks the Sheet:

- **Someone else changed a different field:** both changes are kept.
- **Someone else changed the same field:** nothing is saved. You see a warning with both values, and you choose: **Save changes** again to keep yours, or **discard your edits**.

The certificate and print designers work the same way: if someone saved a design after you opened it, you're asked before it's overwritten.

---

## QR codes on box labels

Scanning a box label can open a **Google Form** with the artwork already filled in. Whoever has the box (a mover, a gallery, someone in storage) types where it is now, from their phone, without the app. Their answer shows up in the artwork's location history in the app.

To set it up (once, about 5 minutes): on the app's home page, click **QR codes on box labels** and follow the steps there. You create the form, link it to the Sheet, and paste its pre-filled link into the app. It's stored in the Sheet, so every computer uses it automatically.

Without a form, the QR code opens the artwork's row in the Google Sheet.

Labels that are already printed keep pointing where they did. Labels printed before the move to Google point to the old Render website and stop working once Render is switched off.

---

## Publishing an update (owner)

Make the change on the `main` branch, commit it, then in Terminal in the project folder:

```
./release.sh 1.0.1 "What changed, in one line"
```

It runs the tests, builds the app, and publishes it on GitHub as a new release. Everyone's app shows an **Install update** bar the next time they open it. Each release needs a higher number than the last one.

To work on the app itself without building it, run `./start.command` (it uses Python from the project folder).

---

## Troubleshooting

| What you see | What to do |
|---|---|
| "Connect to the shared Google Sheet" page | The app has no connection link yet. Paste the link from the owner (Part B). |
| "The connection link has the wrong key" | The connector was set up again. Ask the owner for the current link. |
| "The connector script did not answer properly" | In Apps Script, open **Deploy → Manage deployments** and check **Execute as: Me** and **Who has access: Anyone**. |
| "Could not reach Google" | Check your internet connection. The app needs internet to load and save. |
| "Google's usage limit was reached" | Wait a minute and try again. The app already retries by itself. |
| Images don't appear | Click **↻ Refresh**. If it persists, check that the *Artist Database files* folder still exists in Drive and isn't in the trash. |
| PDF or label fails | The first PDF downloads the PDF engine and takes about a minute. If it keeps failing, quit the app (⌘Q) and open it again. |
| Changes from others don't show | Click **↻ Refresh** on the artwork list. |
