# PIPL — Personal Information Protection Law of the People's Republic of China

China's main personal-data law, in force since 1 November 2021: 74 articles in 8 chapters.

## Where the text comes from

The English translation by Stanford University's DigiChina project:
[Translation: Personal Information Protection Law of the People's Republic of China – Effective Nov. 1, 2021](https://digichina.stanford.edu/work/translation-personal-information-protection-law-of-the-peoples-republic-of-china-effective-nov-1-2021/).

The page shows a Stanford copyright notice and no reuse licence, so the article files are
**not committed**. Only this README is in git. Download the text yourself:

```
venv\Scripts\python.exe scripts\fetch_pipl.py
```

This saves one file per article, `art_NN.md`, in the same layout as the GDPR files
(`# Art. 38 PIPL — Chapter III: ...` title line, then the text). If the download is blocked,
save the page from your browser and run `scripts\fetch_pipl.py --html <saved file>`.

## Chapters

- **Chapter I (Art. 1–12)** — General provisions
- **Chapter II (Art. 13–37)** — Rules for handling personal information (incl. sensitive data, Art. 28–32)
- **Chapter III (Art. 38–43)** — Rules for providing personal information across borders
- **Chapter IV (Art. 44–50)** — Individuals' rights
- **Chapter V (Art. 51–59)** — Duties of personal information handlers
- **Chapter VI (Art. 60–65)** — Departments fulfilling personal information protection duties
- **Chapter VII (Art. 66–71)** — Legal liability
- **Chapter VIII (Art. 72–74)** — Additional provisions

## Known limitation

This is an **unofficial translation**. Only the Chinese text is legally binding, so a citation
like `Art. 38 PIPL` points to a translated version. Wording can differ from other translations
(e.g. "handler" vs "processor"), which can affect retrieval. Check important citations against
the official Chinese text before relying on them.
