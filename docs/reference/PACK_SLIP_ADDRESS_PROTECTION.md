# Pack Slip Address Protection

## Problem
The pack slip address system kept breaking whenever changes were made to pack slip code because the contract between views and templates wasn't enforced.

## Solution: Centralized Context Builder

The address system is now **PERMANENTLY SECURED** through:

### 1. Centralized Context Builder (`orders/packing_slip_context.py`)

**Single Source of Truth**: `build_packing_slip_context()` is the ONLY way to build pack slip context.

**Contract Enforcement**: The function enforces the recipient address contract:
- `recipient_company`
- `recipient_person`
- `recipient_email`
- `recipient_phone`
- `recipient_address_lines` (list)
- `recipient_address_label` (string)

**Automatic Validation**: In DEBUG mode, the function validates the contract and raises AssertionError if violated.

### 2. Views Updated

Both `packing_slip()` and `batch_packing_slips()` views now use `build_packing_slip_context()` instead of manually building context. This ensures the contract is **always** maintained.

### 3. Regression Test

`test_packing_slip_context_contract_enforcement()` will fail if:
- Any recipient_* field is missing
- Types are incorrect (e.g., address_lines is not a list)
- The contract is violated in any way

This test runs on every test suite execution and will catch issues **before** they reach production.

## How to Use

**ALWAYS use the centralized function:**

```python
from orders.packing_slip_context import build_packing_slip_context

context = build_packing_slip_context(
    order=order,
    order_lines=order_lines,
    pakbon_number=pakbon_number,
    pickup_date=pickup_date,
    notes=notes,
    total_quantity=total_quantity,
    total_amount=total_amount,
)
```

**NEVER manually build pack slip context** - this will break the contract protection.

## What This Prevents

✅ Accidental removal of recipient_* fields
✅ Type mismatches (e.g., address_lines being a string instead of list)
✅ Forgetting to include new required fields
✅ Breaking the address system when modifying pack slip code

## Maintenance

If you need to add new fields to pack slip context:
1. Update `build_packing_slip_context()` to include the new field
2. Update the contract validation if needed
3. Update the regression test if needed
4. The contract protection will ensure all views use the new field correctly
