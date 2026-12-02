# Customer Genome CSV order import

**Status** Implemented for historical order exports. A live merchant adapter and recurring
sync are tracked in [OD-01](../decisions/OD-01.md).

## Import a file

1. Sign in as a workspace owner or admin and open **Customer Genome → Repeat buyers**.
2. Choose **Import orders → Download CSV template**. Fill in one row per order in a UTF-8
   CSV, with up to 500 rows and 1 MiB per file.
3. Select the file and choose **Preview CSV**. Check the counts for new, updated,
   unchanged, and qualifying orders. Correct any reported rows and preview again.
4. Choose **Confirm import**. The list and import timestamp refresh after the transaction
   commits. **Find any customer** opens the history for customers with fewer than two
   qualifying orders.

## CSV columns

| Column | Value |
| --- | --- |
| `source_order_id`, `source_customer_id` | Required stable identifiers from the export. Use the same values whenever updating the same order or customer. |
| `ordered_at` | Required ISO date and time with an explicit timezone, such as `2026-11-30T14:00:00+06:00`. |
| `status` | Required. Use `pending`, `paid`, `completed`, `cancelled`, `returned`, or `refunded`. |
| `total_amount`, `currency` | Required nonnegative amount and the workspace currency, normally `BDT`. |
| `refund_amount` | Optional decimal amount. For `refunded`, set it to the order total. |
| `updated_at` | Optional ISO timestamp when first importing. For a correction, use a timestamp newer than the stored one. |
| `customer_name`, `email`, `phone` | Optional. Phone and email are normalized. Shared contacts across conflicting customer IDs require review. |
| `items` | Optional JSON array in one CSV cell. Each item has `product_id`, `product_name`, `quantity` and `line_total`. An omitted value preserves existing line items on correction. Use `[]` to clear them explicitly. |

If the source includes line items, encode the cell with normal CSV quoting. For example,
the decoded value of the `items` cell can be:

```json
[{"product_id":"P-1","product_name":"Kurta","quantity":1,"line_total":"1200.00"}]
```

## How confirmation works

- Preview issues a short-lived token tied to the exact file, operator, and business.
  The server stores no staging copy. Confirmation takes the file and token, locks the
  business for concurrent imports, validates again, and writes the changes and audit
  counts in one transaction. Replays with identical data do not create duplicates.
- The import uses the existing [Customer Genome ingestion](../../backend/xenovarients/platform/sync.py)
  and [qualifying rules](../../configs/qualifying_order_rules.json). It creates no review
  requests or outbound sends. Existing order records keep their customer assignment.
- CSV source IDs use a `csv:` namespace and are unique within the business. This workflow
  assumes a single CSV export source per business. Map IDs before integrating a live
  connector with overlapping history. Product line items populate History and its product
  filter. Live stock and variant availability come from the inventory source.

[Import API](../../backend/xenovarients/api/genome_import.py) ·
[CSV importer](../../backend/xenovarients/platform/order_import.py) ·
[Integration tests](../../backend/tests/integration/test_repeat_buyers_workflow.py)
