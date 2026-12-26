# Installing the MIS Tool by AiFyn

For the person installing it at the client's office. About 20 minutes, plus the first copy of the books.

## Before you start

- A Windows 10 or 11 PC (64-bit) that stays on during office hours, and an administrator login. Use the PC where
  TallyPrime runs.
- TallyPrime open, with the company loaded.
- The file `AiFyn-MIS-Setup-<version>.exe` from AiFyn and, for Telegram, the licence key (`AIFYN-…`).
- Internet is needed only for the licence, Telegram, AI help and the optional downloads.

## 1. Let Tally answer the tool

In TallyPrime: **F1 › Settings › Connectivity**. Set *TallyPrime acts as* to **Both** (or Server) and the port to
**9000**. Restart Tally if it asks. The tool only reads from Tally; it never changes the books.

## 2. Install

1. Double-click the setup file. If Windows shows "Windows protected your PC", check the file came from AiFyn, then
   choose **More info › Run anyway** (this build is not signed yet).
2. Choose **Standard**. (**Custom** adds voice notes, about 650 MB, and chart pictures in Telegram, about 40 MB.)
3. Finish. The dashboard opens at `http://127.0.0.1:8766/v2`, and a desktop shortcut **MIS Tool by AiFyn** is added. It
   starts by itself whenever the PC starts.

## 3. First-time setup

1. Enter the owner's name.
2. Tally port: 9000, unless you changed it.
3. Tick only the features the owner agrees to. Each box says what leaves this PC; nothing is sent for unticked ones.

## 4. Copy the books

Open **Companies** and click **Fetch** on each company. A big company can take several minutes. After that, new
entries are copied every 15 minutes while the company is open in Tally.

## 5. Check the figures (do not skip)

Compare these with Tally's own reports, for the same dates, before anyone relies on the tool:

| In the MIS | In Tally | MIS | Tally | Same? |
|---|---|---|---|---|
| Sales, last full month | Sales Register (excluding GST) | | | |
| Purchases, last full month | Purchase Register (excluding GST) | | | |
| Cash and bank balance today | Cash/Bank Books | | | |
| Who owes us, total | Sundry Debtors (debit balances) | | | |
| Whom we owe, total | Sundry Creditors (credit balances) | | | |
| Net profit, this year to date | Profit & Loss A/c | | | |

If one differs, note both figures and the dates, and tell AiFyn. Overdue days can differ from Tally's bill-wise
report: the tool assumes the oldest bills are paid first, and says so under the answer.

## 6. Telegram and AI help (optional)

1. **Owner settings**: enter the licence key and click **Activate**. Tick the AiFyn bot, and AI help if wanted.
2. **Telegram** page: choose **AiFyn bot (relay)** and save.
3. **Access** page: **Add person**, tick the companies they may ask about, then **Make link** under *AiFyn bot links*
   and send it to them. A link works once, for 15 minutes.
4. They open it, press **Start** and ask, for example, `today's sale and collection`.

The PC must be on for the bot to answer: the books stay on it.

## If something goes wrong

| Problem | Try |
|---|---|
| Dashboard does not open | Wait a minute after starting the PC, then restart it once |
| "Checking Tally…" or a Tally error | Is Tally open, with the company loaded and port 9000 set (step 1)? |
| Figures are old | Is the company open in Tally? Click **Update** on the Companies page |
| Telegram does not answer | Is the PC on and online? Is the licence shown as activated on Owner settings? |
| Anything else | Send AiFyn `C:\ProgramData\AiFyn\MIS\data\logs\mis.log`. Long numbers and bot tokens are masked in it |

**Updating:** run the newer setup file over the old one; books and settings are kept. **Removing:** Windows Settings ›
Apps › MIS Tool by AiFyn; it asks before deleting the copied books.
