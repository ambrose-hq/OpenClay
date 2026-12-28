# Google Sheets

Neither direction needs a connected Google account.

## Import a sheet

The sheet must be shared with "Anyone with the link". Send its link.

```sh
curl -X POST https://api.<domain>/v1/sheets/read \
  -H "Authorization: Bearer $OPENCLAY_TOKEN" -H "Content-Type: application/json" \
  -d '{"link": "https://docs.google.com/spreadsheets/d/<id>/edit#gid=0"}'
```

The reply is `{"csv_text": "..."}`, for the tab in the link or the first tab. Nothing
is saved. Pass the text to `POST /v1/tables/import` for a new table or
`POST /v1/tables/{id}/import` to add rows, with the same `mapping` as a CSV file.

- `422` means the link is not a Google Sheet, the sheet is not shared, or it is over 10 MB.
- `503` means Google asked us to slow down. Try again in a minute.

## Keep a sheet up to date

An owner session makes one live link for a table with
`POST /v1/tables/{id}/sheet-link`. It returns `{"link": "/v1/sheets/<secret>.csv"}` once.
Put the full address into cell A1 of an empty sheet:

```
=IMPORTDATA("https://api.<domain>/v1/sheets/<secret>.csv")
```

Google reads it again about once an hour. The link serves the same rows and columns as
the CSV export, including columns added later. Changes made in the sheet do not come back.

Anyone who has the link can read the whole table, and anyone who can open the sheet can
see the link. It works for 90 days, then make a new one. To end it sooner, call `DELETE /v1/tables/{id}/sheet-link`, make a new link, or
delete the table. `GET` on the same path says when the current link was made
and when it ends. A link can
be read 60 times in 10 minutes.
