Data Export
===========

The ``export`` command is used to export your `Xero`__ data to local files.

__ https://www.xero.com/

What can't be exported
----------------------

* **Bank statements** - apparently for `commercial reasons`__.

  __ https://xero.uservoice.com/forums/5528-xero-api/suggestions/2884040-reconcile-via-the-api

* **Expense Claims** - `Deprecated by Xero`__ and no longer supported.

  __ https://developer.xero.com/documentation/api/accounting/expenseclaims

* **Employees** and other payroll data - Xero `removed`__ the Accounting API's ``Employees``
  endpoint when it retired Global Pay Run. Payroll data lives in Xero's separate, region-specific
  Payroll APIs, which need their own OAuth scopes and are not covered by ``xerotrust``.

  __ https://developer.xero.com/changelog

* **Custom reports** - Xero's `reports API`__ has no support for either running custom reports
  or exporting their configuration.

  __ https://developer.xero.com/documentation/api/accounting/reports

* **History** and **Notes** for endpoints - Not yet implemented.

* **Linked Transactions** - Not yet implemented.

* **Receipts** - `Deprecated by Xero`__ and no longer supported.

  __ https://developer.xero.com/documentation/api/accounting/receipts

* **PaymentServices** - Requires the ``paymentservices`` OAuth scope which is only available after
  `additional Xero partner certification and commercial agreements`__.

  __  https://developer.xero.com/documentation/guides/oauth2/scopes/#organisation-scopes

Basic usage
-----------

**Export everything:**

.. tabs::

   .. group-tab:: Linux/macOS

      .. code-block:: bash

         xerotrust export

   .. group-tab:: Windows (PowerShell)

      .. code-block:: powershell

         xerotrust export

**Export specific data types:**

.. tabs::

   .. group-tab:: Linux/macOS

      .. code-block:: bash

         xerotrust export contacts journals

   .. group-tab:: Windows (PowerShell)

      .. code-block:: powershell

         xerotrust export contacts journals

**Update an existing export:**

This is faster when you already have an existing export.

.. tabs::

   .. group-tab:: Linux/macOS

      .. code-block:: bash

         xerotrust export --update

   .. group-tab:: Windows (PowerShell)

      .. code-block:: powershell

         xerotrust export --update

**Interrupted exports:**

While each type of data is being written, ``exporting.json`` in the tenant's folder records what
was there before. If an export is interrupted, by an error, Ctrl-C or a crash, the next run uses it
to undo the partly written data before carrying on: an update is rolled back and fetched again,
while an interrupted full export of a data type is repeated in full. Data types that were completed
are kept.

If ``exporting.json`` doesn't match what is on disk, for example because the interruption came just
after ``latest.json`` was saved, the export stops with an error instead. Check the data type's files
and ``latest.json``, then delete ``exporting.json`` and run the export again.

File Organisation
-----------------

Exported data is saved in folders organised by tenant name.
The exported files are either `JSON`__ or `JSON Lines`__ making it easy to process with
standard tools.

__ https://www.json.org/
__ https://jsonlines.org/

For the complete file structure, see :doc:`usage`.

Document line details
---------------------

Invoices, CreditNotes and ManualJournals are retrieved using pagination, which includes
the line details omitted by Xero's unpaged collection responses. Every page is fetched
until an empty page is returned, with rate-limit retries applied to each page.

Exports made with older versions may contain empty ``LineItems`` or ``JournalLines``
arrays even for documents with nonzero totals. Re-export these endpoints to replace
that summary-only data. These endpoints are fetched in full even with ``--update``.

An export still writes directly to its destination. A failed request can leave partial
files there, so a completed export should be validated before replacing a known-good backup.


What can be exported
--------------------

Export of the following types of content has been implemented:

**Core Accounting Data:**

* **Accounts** - Chart of accounts structure and details
* **Contacts** - Contact and customer details
* **Journals** - Accounting transactions and journal entries
* **BankTransactions** - Reconciled bank account transaction records
* **BankTransfers** - Bank transfer records between accounts

**Transaction Records:**

* **Invoices** - Sales invoices and bills
* **CreditNotes** - Credit notes for refunds and adjustments
* **Payments** - Payment records and receipts
* **Overpayments** - Customer overpayment records
* **Prepayments** - Supplier prepayment records
* **ManualJournals** - Manual journal entries
* **BatchPayments** - Batch payment records

**Business Operations:**

* **PurchaseOrders** - Purchase order records
* **Quotes** - Quote and estimate records
* **RepeatingInvoices** - Recurring invoice templates

**Reference Data:**

* **Currencies** - Currency definitions and exchange rates
* **TaxRates** - Tax rate configurations
* **Items** - Product and service item definitions
* **TrackingCategories** - Custom tracking category definitions

**Organization Setup:**

* **Organisations** - Organization profile and settings
* **Users** - User accounts and permissions
* **BrandingThemes** - Invoice branding themes
* **ContactGroups** - Contact grouping configurations

If something you need is missing, it should be easy enough to add, please file
a `feature request <https://github.com/cjw296/xerotrust/issues>`_.

Network problems
----------------

If Xero can't be reached, stops responding, or returns a 5xx error, ``export`` logs a warning and
tries the request again, up to four times. It waits 1, 2, 4 and then 8 seconds before each new
attempt. If the last one fails too, the export stops: see "Interrupted exports" above for what
happens when you next run it.

Rate limits
-----------

Xero limits how many requests can be made each minute and each day. When a limit is reached, Xero
says how long to wait, and ``export`` waits that long before carrying on. This can be hours if it
is the daily limit that has been reached.

To stop instead of waiting for a long time, such as when running from a scheduler, give the longest
wait to allow in seconds:

.. code-block:: bash

  xerotrust export --update --rate-limit-max-wait 120

With this, if Xero says to wait for 60 seconds, the export waits and then carries on. If Xero says
to wait for 300 seconds, it stops straight away with an exit status of 75 and a message saying how
long to leave it before trying again. The maximum applies to each wait, not to their total.

Run the same command again to carry on: see "Interrupted exports" above for what happens to
data that was partly written.

See `Xero's documentation`__ for the current limits.

__ https://developer.xero.com/documentation/best-practices/api-call-efficiencies/rate-limits/
