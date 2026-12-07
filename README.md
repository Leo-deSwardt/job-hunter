# Job Hunter

A Windows tray app that finds jobs for you, shows the pay before and after tax, helps you apply in two clicks and watches your inbox for replies.

![Job Hunter listings](docs/screenshot.png)

*Screenshot uses sample listings.*

## What it does

- **Listings by region**: South Africa, UK, Europe and remote jobs worldwide, each in its own tab. Jobs come from Google Jobs, Careerjet, Jooble, company career pages, your job alert emails, Reed, Himalayas, Remote OK, We Work Remotely and more (see Sources below). New listings are fetched every 6 hours (or when you press refresh).
- **Short summaries and a fit score**: Claude (Haiku, to save your plan) reads every listing in the background and writes a two line summary plus a 1 to 5 fit score for your profile. Sort by best match, newest or highest pay.
- **Only jobs you'd take**: each region can have a location rule. South Africa is set to remote jobs anywhere in the country, or jobs within 60 km of Stellenbosch (Cape Town and the Winelands). Adzuna searches near home and for remote work separately, distance comes from each listing's map position, and hybrid jobs far away don't count as remote. Change the town list and distance in Settings.
- **Checks before you apply**: some adverts send you to a paid job site instead of the employer, and some have already closed. When you press Easy Apply, Job Hunter first follows the link. If the application won't reach the employer it tells you why and lets you search for the original advert, cancel, or carry on anyway. Adverts known to lead to a paid site (JobLeads and its "Jobbi" redirects) also carry a **Paid site** tag. The ⊘ button on any job hides every listing from that company.
- **Less noise**: listings must have a search word in the title (or be a junior role that mentions one). Senior roles sink out of the list, titles with words you never want (AI rating gigs, sales and so on) are hidden, and untouched listings older than 45 days are cleared out. Anything Claude rated 4 or 5 always stays. All of this is editable in Settings.
- **Pay before and after tax**: monthly gross and take-home pay. South Africa uses the SARS 2026/27 tables plus UIF. The UK uses 2026/27 income tax and National Insurance. Europe uses the OECD average tax rate for that country, so it is marked as a rough estimate.
- **Click a job to open it** where it was posted.
- **Easy Apply**: writes a cover letter for that job from your CV. If the advert has an email address it saves a Gmail draft with the letter and your CV attached. Otherwise it copies the letter, opens the listing and shows your CV file so you can upload it. **Nothing is ever sent for you.** You check it and press Send yourself.
- **Tracker**: checks Gmail every 30 minutes, matches replies to your applications and tells you about interviews, tests, offers and rejections. LinkedIn messages are picked up through LinkedIn's notification emails. An email only counts as a reply when the sender or subject names the company or the job, and marketing mail from job ad sites is skipped. If it still gets one wrong, press **Not about this job** and the status goes back. **Open email** opens that email in Gmail, in the right account.
- **My info**: one click copy for your name, email, phone, LinkedIn, GitHub and CV files.
- **Tray and hotkey**: lives in the system tray. Press **Ctrl+Alt+J** to show or hide it (you can change the hotkey).

## Setup (about 10 minutes)

1. **Install Python 3.10 or newer** from python.org if you do not have it.
2. **Run `install.bat`**. It creates a private Python environment, installs the packages, runs the self test and makes two shortcuts:
   - `Desktop\Job Hunter` opens the window.
   - `Startup\Job Hunter` starts it quietly in the tray each time you log in.
3. **Add free job site keys** in Settings (any you skip are simply not searched):
   - **Google Jobs** through JSearch: free key, 200 searches a month, at [app.openwebninja.com/signup](https://app.openwebninja.com/signup). Best coverage for South Africa.
   - **Careerjet**: free publisher key at [careerjet.com/partners](https://www.careerjet.com/partners/).
   - **Jooble**: free key at [za.jooble.org/api/about](https://za.jooble.org/api/about).
   - **Reed** (UK jobs): free key at [reed.co.uk/developers/jobseeker](https://www.reed.co.uk/developers/jobseeker).
   - **Adzuna**: now needs a paid plan after 25 test calls, so it is capped at 2 searches a day.
   - Company career pages, Himalayas, Remote OK, We Work Remotely, Arbeitnow, Remotive and Jobicy need no key.
   - **Job alerts**: make free accounts on [PNet](https://www.pnet.co.za), [CareerJunction](https://www.careerjunction.co.za), [Careers24](https://www.careers24.com/jobs/alert/) and [Indeed](https://za.indeed.com), and turn on LinkedIn job alerts. Use the same Gmail as the tracker and Job Hunter adds the jobs from those emails.
4. **Turn on the Gmail tracker** (optional but recommended):
   - Turn on 2-step verification for your Google account.
   - Make an app password at [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
   - Paste your Gmail address and the 16 letter app password into Settings and press **Test connection**.
5. **Check your profile and CV paths** in Settings, then press the refresh button.

Summaries and cover letters use the [Claude Code](https://claude.com/claude-code) CLI with your normal Claude login, so there is no API key to pay for. Without it Job Hunter still works: summaries show the listing text and letters use a simple template.

## Privacy

- Your settings, job database and cover letters live in `%LOCALAPPDATA%\JobHunter`, never in this folder.
- Job site keys and the Gmail app password are stored in Windows Credential Manager.
- Gmail access is read only for the inbox. The only thing Job Hunter writes is drafts.
- Put your own details in `my_profile.json` (copy `my_profile.example.json`). It is git-ignored and only read on first run.

## Sources

Each region lists its sources in Settings, for example `jsearch:za` or `reed`.

- [Google Jobs](https://www.openwebninja.com/api/jsearch) (`jsearch:za`) through OpenWeb Ninja's JSearch API. Google gathers adverts from PNet, Careers24, CareerJunction, LinkedIn, Indeed and company sites. When an advert can be applied for on the employer's own site, that link is used. Capped at 6 searches a day to stay inside the free 200 a month.
- [Careerjet](https://www.careerjet.co.za) (`careerjet:za`, `careerjet:gb`) and [Jooble](https://za.jooble.org) (`jooble:za`): job search engines with free keys. Jooble's free allowance is small, so it gets 2 searches a day.
- Company career pages (`boards`): the employer's own Greenhouse, Lever, Ashby or Workable page, so applying always reaches them. Paste any company's careers link in Settings. It starts with South African employers that had open roles in December 2026: KnowBe4, Luno, Ozow, OfferZen, HyperionDev and 2U.
- Job alert emails: PNet, CareerJunction, Careers24, Indeed and LinkedIn email you new jobs for searches you save. Job Hunter reads those emails (read only) and adds the jobs. Nothing is scraped from the sites.
- [Himalayas](https://himalayas.app) (remote jobs open to people in South Africa), [Remote OK](https://remoteok.com) and [We Work Remotely](https://weworkremotely.com): remote jobs, no key. Each listing links back to the site it came from, as they ask.
- [Adzuna](https://www.adzuna.com): South Africa by default (`adzuna:<country>` works for gb, de, nl, fr and more on a paid plan). Calls per day are capped.
- [Reed](https://www.reed.co.uk): UK jobs with a free key.
- [Arbeitnow](https://www.arbeitnow.com): Europe (mostly Germany) and a UK feed, no key, for personal use.
- [Remotive](https://remotive.com) and [Jobicy](https://jobicy.com): remote jobs, no key. Their fair use rules ask for light polling and attribution, so Remotive is fetched at most every 12 hours, Jobicy at most once an hour, and every listing links back to the original site.
- Tax figures: SARS 2026/27 tax tables, HMRC 2026/27 rates and the OECD *Taxing Wages 2026* report. Take-home pay is an estimate and ignores pension, medical aid and other deductions.

## Project layout

```
app.pyw              tray icon, hotkey, single instance
window.py            the window and the bridge to the page
hotkey.py            global show/hide hotkey
hunter/
  service.py         refresh, summaries, Easy Apply, tracker, timers
  sources.py         Adzuna, Reed, Arbeitnow, Remotive, Jobicy and the before-you-apply link check
  feeds.py           Google Jobs, Careerjet, Jooble, career pages, Himalayas, Remote OK, We Work Remotely
  alerts.py          job alert emails turned into listings
  location.py        remote or near-home rule per region
  tax.py             before and after tax
  ai.py              Claude Code CLI helpers with fallbacks
  mail.py            Gmail IMAP drafts and inbox reading
  monitor.py         matching and classifying replies
  db.py              SQLite storage
  config.py          settings and secrets
web/                 the interface (HTML, CSS, JS)
tests/               self tests (python -m unittest discover -s tests)
```

## License

MIT
