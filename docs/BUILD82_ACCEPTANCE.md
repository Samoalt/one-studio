# AutoBonds Studio 1.8.2: Opportunities from the national tender market (build 7.2)

## What it does

| You can | How |
|---|---|
| See every open tender on the portal | Opportunities → Open tenders. The list comes from `api.autobonds.co.ke/tenders/active` (495 active when checked on 29 Nov 2026). Filter by search, procuring entity, closing window (3/7/14/30 days), sector, category and method. "Show" filters: site visit, tender security, with documents, new this week. Sort by closing soonest, newest or tender fee. 40 per page. |
| See sectors | Each tender shows two labels. The portal's own procurement category (Goods / Works / Non Consultancy / Consultancy) is shown as published. Studio's sector (16 sectors, e.g. Roads, bridges & drainage; Medical & laboratory) is read from the title. |
| Watch a tender | **Watch** on any row or tender page. The watchlist is shared by your office. Watched tenders' site visits appear on the Overview, in Site visits → Your watchlist, and in a calendar file (.ics). |
| Add it to my tenders and work on it | **Add to my tenders** creates one tender for your office (the same reference is never added twice). The worker fetches every tender document from the portal into it and starts Studio's reading. You then choose the bidding company and assess, exactly as for an uploaded tender. |
| View or download the documents | Every document has **View** (opens inside Studio's document viewer) and **Download**. The first open fetches it from tenders.go.ke and keeps a copy, so it is not fetched again. |
| See site visits coming up | Opportunities → Site visits & meetings, grouped by week. The portal publishes no site-visit field, so Studio reads each open tender's notice and tender document for site visits and pre-bid meetings. Each entry gives the date, time, whether it is mandatory, the quoted sentence, and the document and page it came from (one click opens it there). When two documents give different dates, Studio says so. Tenders that mention a site visit without a date are listed separately. |
| Tender security | Read from the documents (amount, document, page), or "Tender-securing declaration". This also feeds your tender's opportunity page. |
| Analytics | Open tenders by sector, category and method. Closing per week (next 8 weeks). Published per week (last 12). Who is buying. Awards: value by month and financial year, biggest buyers, top suppliers (your competition), and value by sector. |
| Awards and competitors | Contract awards tab: 16,019 published awards when checked, searchable by supplier, entity, title or reference. Supplier and entity profiles show customers/suppliers, sectors and every award. A tender page shows who usually wins at that entity and similar past awards (median and range, labelled as a reference for scale, not an estimate). |

## Safeguards

- **Nothing is invented.** Every tender, award and site visit comes from the feed or from the tender's own document, with document and page. Values are as published.
- **Documents come only from the feed's hosts** (tenders.go.ke, api.autobonds.co.ke), over HTTPS, with an 80 MB cap. A link to anywhere else is refused.
- **Paging is discovered.** The feed returns 25 records at a time, and `?page=` was not honoured when checked. Studio tries the common paging styles and keeps the one that returns new records. If none works, the run is recorded as **partial** (e.g. "25 of 495"), the page says so, and `MARKET_FEED_PAGE_PARAM` can be set.
- **A failed or partial update never removes tenders.** Only a complete run marks tenders that left the portal's active list. The page shows the last successful update and any failure.
- Market data is shared across offices because it is public. Watchlists and adopted tenders belong to the office.

## Tests

`tests/test_zmarket.py` covers:
- paging discovery with every record stored;
- site visit, pre-bid meeting and tender security read from a PDF (dates, time, mandatory, page);
- opening minutes are not read;
- watch, watchlist, site visits and the .ics file;
- tender page, document view and download;
- add to my tenders (worker fetch, reading starts, never twice);
- analytics, awards, and entity and supplier pages;
- refusal of non-portal URLs;
- a failed run that keeps the tenders;
- the partial run.

Full suite: **98 passed, 1 skipped**.

## Not verified here

This build environment cannot reach api.autobonds.co.ke, so the screenshots use a synthetic feed in the real shape (140 tenders, 1,800 awards). The real feed's fields were checked through a web fetch on 29 Nov 2026:
- tenders: `tender_id`, `tender_ref`, `tender_title`, `procuring_entity`, `procurement_category`, `procurement_method`, `financial_year_name`, `publish_date`, `close_date`, `tender_fee`, `tender_validity_days`, `venue`, `reservation_scheme`, `submission_method`, and `documents[{id, doc_type, file_name, url, downloaded_at}]`;
- awards: `award_date`, `tender_ref`, `clean_reference_no`, `tender_title`, `procuring_entity`, `supplier_name`, `supplier_email`, `supplier_phone`, `contract_value`, `contract_number`, `financial_year_name`.

The first refresh on your machine is the live check: the line under the page title shows "N of 495 received".
