# Privacy policy section: automated matching (draft)

**Draft for legal review. Not legal advice.** An Australian lawyer must check this before it is published.
**Must be in the published privacy policy by 10 December 2026.**

From 10 December 2026, the Privacy Act (Australian Privacy Principle 1, as changed by the Privacy and Other Legislation Amendment Act 2024) requires a privacy policy to say when a computer program makes decisions, or does things substantially and directly related to making decisions, that use personal information and could significantly affect people. The policy must name the kinds of personal information used and the kinds of decisions. Mining Match's match score very likely counts, because it affects which candidates employers see and in what order.

Words in [square brackets] are placeholders to fill in.

---

## Wording to paste into the privacy policy

### How we use automated matching

[Mining Match Pty Ltd, ABN ________] ("we") uses a computer program to compare candidates with jobs. It gives each candidate a match score for each job and ranks candidates. This section explains what information it uses, what it affects, and what you can do about it.

**What information the program uses**

Only the details you put in your profile and the details of the job:

- your licences and tickets, and their expiry dates
- your qualifications
- your skills and how many years you have in each
- your work experience: the roles you have held and for how long
- your location, and whether you are willing to relocate or work FIFO

The job's requirements and start date are used to check these. For example, a licence must still be valid on the job's start date.

**What the program never uses**

Your name, age or date of birth, sex or gender, race or ethnicity, disability or health, photos, your contact details, the documents you upload, or notes that employers write about you. When two candidates have the same score, the order is decided by an internal reference number, not your name.

**How the score is worked out**

Each part of your profile is compared with what the job asks for, and the parts are combined into a score from 0 to 100:

| Part | Share of the score |
|---|---|
| Licences and tickets | 30% |
| Qualifications | 20% |
| Skills | 25% |
| Work experience | 20% |
| Location, or willingness to relocate or work FIFO | 5% |

If a job doesn't ask for one of these, that part is left out and the others are scaled up. You are marked **eligible** for a job if you hold every licence and qualification the job requires, and no required licence has expired by the start date. We also show a warning if a licence expires within 90 days of the start date.

**What the score affects**

The score and the eligible mark can affect:

- whether you appear in an employer's search results for a job, and how high
- whether you are shown to an employer who has chosen to see only eligible candidates, or only candidates above a minimum score
- whether you appear at all in a large search, because each search shows an employer at most 100 candidates
- the order in which jobs are suggested to you

**What the score does not decide**

The program does not decide who is contacted, interviewed or hired. A person at the employer makes those decisions. Employers see your profile without your name or contact details. Your contact details are only given to an employer after you agree.

**Your choices**

- **See your score and the reasons.** For each job you can see your score and why: for example, a missing ticket or a licence that is about to expire. Employers see the same reasons.
- **Fix or update your details.** You can change your profile at any time. Scores are worked out again from your current details.
- **Hide your profile.** Turn off "Show my profile to employers" and you won't appear in any search.
- **Ask a person to look at it.** If you think a result is wrong, or want it explained, email [privacy@________]. A person will review it and reply within [30] days.
- **Get a copy of your data, or delete your account**, from your account page.
- **Complain.** Contact us first at [privacy@________]. If you are not happy with our reply, you can complain to the Office of the Australian Information Commissioner: oaic.gov.au, 1300 363 992.

This section applies from [10 December 2026].

---

## Notes for your lawyer

1. **Employer filters.** Employers can choose "eligible only" or a minimum score, and each search returns at most 100 candidates (`EMPLOYER_MAX_RESULTS` in `python/access_control.py`). Should those be described as our decisions, the employer's, or both? The draft describes them as things the score affects.
2. **Telling candidates in the app.** The law only requires the privacy policy. Should candidates also see a short notice about automated matching when they sign up or on their profile page?
3. **OAIC guidance.** Check the wording against the OAIC's final automated decision-making guidance (published around October 2026). In particular, check whether "materially assisting" a person's decision is caught.
4. **Review promise.** The draft promises a human review within [30] days. Confirm that's workable, or change it.
5. **Discrimination.** The draft says protected attributes are never used. Confirm the claim is safe. Note that location and willingness to work FIFO are used and could be argued to act as stand-ins for other attributes.
6. **Rest of the policy.** This is one section. The full APP 1 privacy policy also needs: what is collected and why, who it is shared with (employers, after consent), storage in Australia, access and correction, complaints, how long data is kept, and the data breach process. `docs/PRIVACY_AND_CONTRACTS.md` lists what the app already does for each.

## Where each fact comes from in the code

| Statement in the draft | Source |
|---|---|
| Information used, and nothing else | `python/matching_engine.py`: reads `licences`, `qualifications`, `skills`, `experience`, `location`, `willing_to_relocate`, `willing_fifo` |
| Weights 30/20/25/20/5, and skipped parts scaled up | `DEFAULT_WEIGHTS` in `python/matching_engine.py`; README "Scoring rules" |
| Eligible rule, and the 90-day warning | `EXPIRY_WARNING_DAYS = 90` in `python/matching_engine.py`; README "Scoring rules" |
| Ties by internal reference, not name | README "No name leaks through ordering" |
| At most 100 candidates per search | `EMPLOYER_MAX_RESULTS = 100` in `python/access_control.py` |
| Eligible-only and minimum score filters | `eligible_only`, `min_score` in `python/api.py` |
| Anonymous until consent; hide profile; data download; delete account | `docs/PRIVACY_AND_CONTRACTS.md` |

If the matching code changes, update this section and the published policy.
