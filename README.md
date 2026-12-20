# Amazon Buy Trigger

This repo now includes a local web app for uploading the ConsumerProduct
availability workbook, searching products such as “Marvel Legends” or “Monster
High,” and enriching matching rows with Keepa Amazon data.

## Run the app

```bash
python3 -m pip install -r requirements.txt
export KEEPA_API_KEY="your_keepa_api_key"
python3 app.py
```

Open `http://localhost:8765`, upload the `.xlsx` file, and search the catalog.
The app uses `QAV` as available quantity and the workbook’s `Sale Price` as
your price. Click `Load Keepa data` to request Amazon price, estimated monthly
sales, and seller count for the uploaded rows.

Keepa calls are server-side so the API key is not exposed to the browser. The
first version sends up to 40 UPC/product identifiers per refresh; Keepa may
return fewer matches when an identifier is not indexed as an Amazon product.
The workbook’s UPC column is sent to Keepa as a product-code lookup and the
returned Amazon ASIN is used for the Amazon link and metrics.

Expanded rows also include a profitability estimate. It uses the workbook’s
`Sale Price` as cost, the Keepa Amazon price as resale price, $12 shipping, a
15% referral fee, and a $0.88 fixed fee. It shows profit, ROI, margin,
break-even sale price, estimated payout, total fees, and maximum cost at 25%
ROI. Amazon fee schedules can vary by category and selling plan, so these are
estimates and the assumptions are shown in the app.

## One-time API key setup on macOS

You can save the key as an environment variable instead of entering it in the
app. In Terminal, run this once, replacing the placeholder with your real key:

```bash
echo 'export KEEPA_API_KEY="your_keepa_api_key"' >> ~/.zshrc
source ~/.zshrc
```

The key is not committed to this project. The included `Start Amazon Buy
Trigger.command` launcher loads `~/.zshrc`, starts the server, and opens the
app in your browser. Double-click that file whenever you want to use the app.
If you install Python somewhere other than `python3`, set `PYTHON_BIN` in your
shell environment to its full path.

## Host the web app online

GitHub Pages can host the browser interface, but it cannot safely run the
Python Keepa backend or store the Keepa key. The included deployment setup uses
GitHub Pages for the interface and Render for the private API server.

1. Create a GitHub repository and push this project to its `main` branch.
2. In Render, choose **New → Web Service**, connect the repository, set the
   service root directory to `CatalogKeepaComparison`, and use the included
   `render.yaml` blueprint. Add your real `KEEPA_API_KEY` as the private
   environment variable when prompted.
3. Copy the Render service URL, such as
   `https://amazon-buy-trigger-api.onrender.com`.
4. In GitHub, open **Settings → Secrets and variables → Actions → Variables**
   and add `API_BASE_URL` with that Render URL.
5. In **Settings → Pages**, select **GitHub Actions** as the source. Push to
   `main` or run the `Deploy Amazon Buy Trigger` workflow manually.

The GitHub Pages workflow writes the API URL into `web/config.js` at deploy
time. The Keepa key stays only on Render and is never shipped to the browser.
The local app continues to work with an empty API URL in `config.js`.

## Existing analyzer

This small script looks across multiple Keepa `ProductFinder` exports and flags
ASINs that appear to have:

- strong demand in a foreign marketplace
- thin supply or low seller count in that marketplace
- a matching US listing that could act as a supply source

It is a heuristic, not a guarantee. Amazon does not publish a simple "this will
trigger a buy from a US third-party seller" rule, so the script ranks likely
candidates instead of promising a specific outcome.

## Run

```bash
python3 keepa_cross_market_analyzer.py
```

By default, the script scans `./ASINs/*.csv`.
When you run it with no explicit output path, it also saves a timestamped CSV
under `./results/`.

## Options

- `--input-dir ASINs` changes the default folder to scan
- `--top 25` prints the top 25 rows in text mode
- `--min-score 0.15` filters out weak candidates
- `--csv output.csv` writes machine-readable output
- `--json output.json` writes JSON output

## What It Uses

The script scores each ASIN using fields such as:

- `Sales Rank: Current`
- `Monthly Sales Trends: Bought in past month`
- `Reviews: Rating Count`
- `Total Offer Count`
- `New Offer Count: Current`
- `New FBA Offer Count: Current`
- `New FBM Offer Count: Current`
- `Amazon: Current`
- `Buy Box: Winner Count 90 days`

It then compares the best foreign-market row against the US row for the same
ASIN and ranks the strongest cross-market opportunities first.

The new `Top FX USD` columns convert each row’s current price to USD using
ECB reference rates when available, with a local fallback if the live fetch
fails.
