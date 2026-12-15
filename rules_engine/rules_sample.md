# Data rules: sample set

These rules tell the engine how to turn each incoming record into a standard record. They are written the way a finance manager would write them. Each rule says what the engine must do, not how to code it.

1. **One record each.** Every row in every file becomes one standard record. For SAP invoices use the posting date, for Tally the voucher date, and for the bank the transaction date.

2. **Direction.** Money coming in is "in" and money going out is "out".
   - Tally: Debit is in, Credit is out.
   - Bank: Credit is in, Debit is out.
   - SAP: sales invoices are in, purchase invoices are out.

3. **Amount.** For SAP invoices, use the gross amount. For everything else, use the amount of the voucher or bank line. Always store it as a positive number.

4. **Party.** If the record is with one of our customers or vendors, store their ID from the SAP master (for example C10061 or V20104), even when the name is spelled differently. Leave it blank for anything else, such as salaries, taxes, rent, loan instalments, bank charges and interest.

5. **Category.**
   - Sales invoices are "Revenue". Money received from customers is "Collections".
   - Purchase invoices and payments to vendors take the vendor's category:
     - "Materials": suppliers of cement, steel, sand, aggregates, ready-mix concrete, bricks, hardware, electrical goods and cables, plumbing items, paint, tiles, glass, timber, granite and waterproofing.
     - "Subcontract": labour and work contractors, such as shuttering, bar bending, fabrication, painting, electrical and earthwork contractors.
     - "Equipment hire": hire of earthmovers, cranes, transit mixers and scaffolding.
     - "Professional fees": consultants, architects, surveyors, security services and testing labs.
     - "Logistics": transport and fuel.
   - Salaries are "Payroll". GST, TDS and PF/ESI payments are "Statutory". Office rent is "Rent". Loan instalments are "Finance cost".
   - Bank charges are "Bank charges". Interest credited by the bank is "Interest income".

6. **Reference.** Find every invoice or bill reference the record mentions, in any of its text fields. Store each one in standard form:
   - Customer invoices: INV- followed by the number, for example INV-2113.
   - Vendor bills: prefix/number/26-27, for example SBC/897/26-27.

   Keep a reference only if it matches an invoice of the same party in SAP. If there are several, sort them and separate them with ";". If there are none, leave the field blank.

7. **Flags.** Store these sorted and separated by ";":
   - "high_value" when the amount is ₹10,00,000 or more.
   - "no_reference" for a Tally receipt or payment, or a bank line, that is with a customer or vendor but has no reference.
   - "cheque" for bank lines that are cheque payments or cheque deposits, and for Tally vouchers whose narration mentions a cheque number.
