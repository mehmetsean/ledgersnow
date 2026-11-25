INSERT INTO RAW.chart_of_accounts_json (doc, _file_name, _loaded_at)
SELECT PARSE_JSON(?), ?, ?;
