# Reference consistency audit

Original inputs and reports remain intact. Before any v3 predictions on this suite, two old draft labels were corrected by catalog/schema consistency:

- First-set question 34: category-wise stock can be answered with separate main-unit groups, as established by the existing category-stock catalog example. It must not sum unlike units.
- First-set question 55: named Brufen 400 sale can use the recorded line subtotal. The ordinary sale-money convention must apply consistently to named products and whole-store questions.

New expected plans and independent SQL are kept in the v3 protocol, not substituted into old reports. Neither question enters training or few-shot examples. Both 100-question user sets are now development-informed regression cases; they are not called untouched holdouts. Business definitions remain provisional.

## Post-attempt-003 adjudication

First-set Q64 was incorrectly marked clarification. Inventory and sales each contain exactly one Glucophage 500mg Tablets entry; 850mg and XR 1000mg do not match the explicit strength. Recorded medicine sale uses line SUB_TOTAL, consistently with Q55 and the catalog. Corrected to previous-calendar-month line revenue with a product filter. This was discovered after prediction; attempt_003 preserves the original failure and label. A separate SQL join and calendar predicate verify the new reference. This is a documented label correction, not untouched holdout evidence.

## Post-attempt-005 confirmation adjudication

Confirmation case 011 copied a current-month label even though its new wording did not include a date. Corrected the expected period to unspecified, retaining the question. The independent SQL reference now uses all recorded rows, under the established no-invented-dates rule. Attempt_005 retains the faulty original reference and failure. Confirmation is now debugging-informed regression; a new balanced final-check set is frozen before its first predictions.
