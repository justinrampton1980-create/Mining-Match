# Launch plan

Last updated 29 November 2026. This is the short version of what's left to get Mining Match in front of real candidates and employers, in the order to do it, and who does each part. [STATUS.md](../STATUS.md) says what's built; [DEPLOYMENT.md](DEPLOYMENT.md) has the server steps and the final checklist.

## Where things stand

The software is built and tested. Admins log in with two-factor, anyone can download their data, employers can close their account, uploads are virus-scanned, and invoicing, reminders, monitoring and encrypted backups are in. What is **not** done is mostly outside the code:

- it has never run on a real server;
- the legal documents aren't written;
- nobody independent has tried to break it.

"Launch" here means a **pilot**: a small number of real candidates and employers, at your own web address, with the legal and safety boxes ticked. Growing beyond that comes after (see the end).

## The steps, in order

Steps 2 to 4 take the longest to arrange, so start them straight away, alongside step 1.

| # | Step | Who | Done when |
|---|---|---|---|
| 1 | **Buy the domain.** Name chosen: `justoandsons.com` (not bought yet; the `.com.au` needs an ABN and a name that matches the business). Domain only: no hosting, website builder or email add-ons. Auto-renew on, privacy protection on, two-factor on the registrar account. The app will live at `miningmatch.` followed by the domain. | You | The registry lists it, and the address is written into [DEPLOYMENT.md](DEPLOYMENT.md). |
| 2 | **Lawyer.** Privacy policy (it must say candidates are scored and ranked automatically, what is used, and that employers decide; that rule starts **10 December 2026**), candidate terms, employer placement terms, and a check that the placement-only model stays outside labour-hire licensing. Details: [PRIVACY_AND_CONTRACTS.md](PRIVACY_AND_CONTRACTS.md). | You and a lawyer | The documents are written and ready to publish. |
| 3 | **Independent security tester.** Needed before real candidate data goes in. | You and a tester | A report, with every serious finding fixed. |
| 4 | **Accountant.** Whether and when to register for GST, and a check of a test invoice. | You and an accountant | They have approved a sample invoice. |
| 5 | **A server in Sydney, and an email-sending service.** The steps are in [DEPLOYMENT.md](DEPLOYMENT.md), but they are command-line steps and the backup key has to be made on a computer. Recommended: an IT contractor for a few hours, following the guide. | You buy the accounts; a contractor sets up | The site opens at your address over https, and email sends. |
| 6 | **Go-live checklist on the real server** (the list at the end of [DEPLOYMENT.md](DEPLOYMENT.md)): virus scanning, real email, two-factor with a real authenticator app (nobody has scanned the QR code yet), two admins, monitoring plus an outside uptime monitor, encrypted backups and a tested restore. | Contractor, with you | Every box is ticked. |
| 7 | **Security test** against that server, using fake data. | Tester | Findings fixed and re-checked. |
| 8 | **Publish.** The lawyer's documents, the fee terms (in the app, under Admin), and the billing details (ABN, bank account). | You, with the lawyer and accountant | A test hire produces a correct invoice. |
| 9 | **Soft launch.** A handful of people you know, then marketing. | You | A few real hires have gone through. |

## Waiting on you

- Buy the domain and tell Claude what you bought.
- Business name, ABN, state and contact details, to fill in the two one-page briefs (one for the lawyer, one for the security tester).
- Who sets up the server (a contractor is recommended), and which email-sending service to use.
- Whether to also buy the `.com.au` name.

## Small things in the code

None of these blocks the launch.

- Licence renewal cycles in `db/catalog_seed.json` are general guidance and need checking against the regulators.
- Admin accounts can be suspended but not deleted.
- The two-factor secret is stored as is in the database; it could be encrypted, and owners could be emailed when two-factor changes (an alternative version of the two-factor work, kept on the branch `claude/account-access-security-atfxfl`, has both).

## After the pilot

PostgreSQL instead of SQLite before growing; uploads in Australian cloud storage; automatic checks of licence registers; partial payments, credit notes and subscriptions; charts on the dashboards; native phone apps.
