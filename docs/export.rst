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

* **History** and **Notes** for endpoints - `Not supported`__ by the ``pyxero`` library.

  __ https://github.com/freakboy3742/pyxero/issues/382

* **Linked Transactions** - `Not supported`__ by the ``pyxero`` library.

  __ https://github.com/freakboy3742/pyxero/issues/383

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


Fixed assets
------------

``xerotrust export`` includes fixed assets, asset types and settings by default.
``xerotrust login`` requests ``assets.read`` alongside the accounting scopes. Existing
connections must run ``login`` again and approve that scope before exporting assets;
refreshing an existing token does not grant new permissions. The old ``login --assets``
flag remains accepted, but is no longer required.

To export just the register, use ``xerotrust export FixedAssets --path PATH`` or
``xerotrust export-assets --path PATH``. The standalone command discovers connected
tenants directly and creates their directories and ``tenant.json`` metadata, so no
prior accounting export is needed. Use ``--tenant TENANT_ID`` to select a connected
tenant. Explicit accounting endpoint selections, such as ``export Invoices``, do not
request assets.

All three asset statuses (draft, registered and disposed) are paged and checked against
the API's advertised totals. Each asset is then fetched individually because collection
responses omit fields such as descriptions and original-invoice links. Complete JSON
responses are preserved under ``fixed-assets/``.
A manifest containing counts and SHA-256 hashes is written only after all requests succeed.
Missing permissions, changed pagination, duplicate IDs or request failures make the command
fail; no complete manifest is published for a failed asset export. Run it in staging
and validate its manifest before publishing a backup. Fixed assets are always fetched
in full, including with ``--update``.

The Assets API has a different base URL and response shapes from the Accounting API.
pyxero 0.9.5 does not provide an Assets manager, so the small ``read_api`` adapter reuses
its OAuth credentials for authenticated GET requests and preserves the raw JSON and
pagination metadata. It also bounds transport retries and signals quota exhaustion.

The register reflects what the Assets API exposes; it is not a complete organisation
restore procedure or an export of reports and asset document attachments.

What can be exported
--------------------

.. note::

   ``xerotrust export-files --path PATH --cache CACHE`` adds uploaded files and
   their document associations from the Files API, including the inbox. Run it after
   an export has created the tenant directories and ``tenant.json`` metadata. The cache
   must be private and outside the export. Preserve it across failures and daily
   quota resets. ``--reserve-requests 200`` leaves API capacity for other work.

   Each binary is stored under its UUID, with the original name and complete
   metadata in ``files/index.json``. Sizes are checked during streaming, and
   SHA-256 hashes cover both cached content and exported files. Cached binaries
   are reused only when metadata and local hashes match. Associations are refreshed
   for every completed export cycle. A quota-limited cycle can span several days;
   the manifest records its time range and the index records individual check times.
   This is not an atomic point-in-time view of a changing Xero organisation.

   A missing ``files/manifest.json`` means the export is incomplete, even if some
   binaries exist. Do not publish it as a completed backup. Daily quota exhaustion
   stops the command without waiting all day; the next invocation resumes the cycle.

Export of the following types of content has been implemented:

**Fixed Assets:**

* **FixedAssets** - Register details for every status, asset types and settings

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

