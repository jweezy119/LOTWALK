# LOTWALK site compatibility matrix

Observed on 2026-12-10 with `lotwalk --dry-run` (headless Chromium, no inquiries
submitted). "Form ready" means the tool reached a vehicle details page, found the
inquiry form, and filled the test lead fields.

## Dealership homepages

| # | Homepage | Outcome | What the site did |
| --- | --- | --- | --- |
| 1 | `https://www.koons.com` | Form ready | Multi-step CTA: `I'm Interested` -> choose option -> Continue -> form |
| 2 | `https://www.kunescountry.com` | Form ready | Redirects to `shopkunes.com`; VIN-based detail URLs |
| 3 | `https://www.gurleyleep.com` | Form ready | Model listing -> vehicle; modal inquiry form |
| 4 | `https://www.bommarito.com` | Form ready | Dealer.com-style VDP; Bootstrap modal lead form |
| 5 | `https://www.morries.com` | Form ready | JSON-LD vehicle URLs; CTA is a no-href anchor |
| 6 | `https://www.lafontaine.com` | Form ready | Redirects to `familydeal.com`; Dealer.com-style flow |
| 7 | `https://www.friendlyford.com` | Form ready | Test-drive lead form is the VDP's inquiry path |
| 8 | `https://www.ourismanauto.com` | Form ready | Redirects to `ourismancars.com`; e-price form |
| 9 | `https://www.nalleycars.com` | No inquiry form | Vehicle page opened, but no fillable email form was found |
| 10 | `https://www.claycooley.com` | No inquiry form | Vehicle page opened; only payment calculator/test-drive widgets |
| 11 | `https://www.hawkauto.com` | CAPTCHA blocked | Cloudflare challenge on `hawkford.com` |

**8 of 11 real dealership homepages reached a fillable form (73%).** The
evaluation target is 7/10.

## Domains that were not dealerships

These were rejected rather than counted as failures:

| Homepage | Detection |
| --- | --- |
| `https://www.serramonte.com` | Parked / for-sale domain |
| `https://www.napletonford.com` | Parked / for-sale domain |
| `https://www.shermanauto.com` | GoDaddy for-sale page |
| `https://www.ryanauto.com` | GoDaddy parked page |
| `https://www.bochauto.com` | Parked / for-sale domain |
| `https://www.continentalautos.com` | Redirects to an unrelated retail site |
| `https://www.bermingham.com` | Industrial controls company, not a dealership |
| `https://www.schimmerauto.com` | Placeholder domain with no site content |

## Blocked at the network edge

These answered HTTP 403 to an automated client (checked with curl using a normal
browser user agent). They were not run through the browser; many use
Cloudflare/Akamai-style bot protection.

`autonation.com`, `zeigler.com`, `golfmillford.com`, `arlingtonhonda.com`,
`lithia.com`, `curriemotors.com`, `westfieldford.com`, `billjacobs.com`,
`elmhursttoyota.com`, `patrickcars.com`, `kellyauto.com`, `suburbanauto.com`,
`fusz.com`, `suntrup.com`, `loufusz.com`, `walserauto.com`, `lutherauto.com`,
`group1auto.com`, `hendrickcars.com`, `sonicautomotive.com`,
`penskeautomotive.com`, `herbchambers.com`, `carlblack.com`,
`checkeredflag.com`, `rickhendrick.com`

## Failure classes and current handling

| Class | Example | Handling |
| --- | --- | --- |
| Parked / unrelated domain | bochauto.com | Detected and reported as no inventory |
| Bot challenge | hawkauto.com | Waits up to 20s (one reload), then reports `CAPTCHA_BLOCKED` |
| Listing page mistaken for a VDP | nalleycars.com (fixed) | Many specific vehicle links now disqualify a details page |
| No inquiry form on the VDP | claycooley.com | Reported as `NO_INQUIRY_FORM`; only payment/test-drive widgets exist |
| Multi-step CTA | koons.com | Follows up to four intermediate steps |
| Iframe form | mock v3 | Searches every frame |
| Shadow-DOM form | mock v8 | Traverses open shadow roots |
| Challenge that clears | mock v9 | Waits through the interstitial and continues |
| Late-rendered inventory | hawkford.com | Waits up to 8s for visible vehicle cards |
