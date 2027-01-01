Changes
=======

1.4.0 (1 Jan 2027)
------------------

- ``xerotrust login`` now requests Xero's granular scopes, as Xero stops supporting two of the scopes
  requested by previous versions in September 2027. Run ``xerotrust login`` again before then, as
  refreshing a token only keeps the scopes granted when you logged in. Permission to read fixed
  assets is also requested, ready for when they can be exported. See :doc:`authentication` for
  details.

- Added ``--rate-limit-max-wait`` to ``export``, to stop with an exit status of 75 rather than wait
  for longer than the number of seconds given when Xero's rate limits are reached. See :doc:`export`
  for details.

- Requests for data and token refreshes are now tried again, up to four times, if Xero can't be
  reached, stops responding or returns a 5xx error.

- ``explore`` now waits when Xero's rate limits are reached, as ``export`` already did.

- `pyxero`__ is no longer used, as it has been archived. Existing authentication files will
  continue to work.

  __ https://github.com/freakboy3742/pyxero

- Python 3.15 is now tested and supported.

- Fixed a bug where commands could hang forever if a connection to Xero stalled.

- Fixed a bug where exports that took longer than the 30 minutes an access token lasts would fail.
  Tokens are now refreshed part way through when needed.

- Fixed a bug where any failure to refresh a token gave a message saying that you needed to log in
  again. This now only happens when Xero rejects the refresh token.

Thanks to jakemike1 for the work on limiting how long exports wait.

1.3.0 (4 Dec 2026)
------------------

- Exports interrupted by an error, Ctrl-C or a crash are now rolled back by the next run: an
  interrupted update is undone and fetched again, while an interrupted full export of a data type is
  repeated in full. Completed data types are kept. See :doc:`export` for details.

- Added ``--version`` to report the installed release.

- Fixed a bug where ``export --update`` appended an endpoint's whole history to its existing files
  when ``latest.json`` had no entry for it, such as after a full export of only some endpoints.
  ``latest.json`` is now saved as each endpoint completes.

- Fixed a bug where ``export --update`` of bank transactions requested later pages with a
  later ``If-Modified-Since`` than the first, which could skip transactions.

1.2.0 (26 Nov 2026)
-------------------

- ``Invoices``, ``CreditNotes`` and ``ManualJournals`` are now exported using pagination, so their
  ``LineItems`` and ``JournalLines`` are included. These endpoints are fetched in full even with
  ``--update``, and exports made with older versions should be re-exported to replace their
  summary-only data. See :doc:`export` for details.

- Fixed a bug where a full export aborted with a 404 because Xero has removed the Accounting API's
  ``Employees`` endpoint. It is no longer exported.

- Fixed a bug where ``export --update`` raised a ``KeyError`` when ``latest.json`` was saved before
  Xero started returning a date field, such as ``CreatedDateUTC`` on accounts.

- Fixed compatibility with click 8.4, which is now the minimum supported version.

Thanks to jakemike1 for the paginated exports.

1.1.0 (2025-07-08)
------------------

- Added export support for most endpoints, with exclusions explained.
- Improved error handling with better context when exceptions occur during export.
- Added an AI-friendly version of Xero's API documentation in ``api-docs/`` directory.
- Added rate limiting to all simple endpoints.

1.0.0 (2025-06-27)
------------------

First stable release.

- Added ``reconcile`` command to compare and validate data consistency between sources.
- Added bank transactions export functionality.
- Re-worked ``journals check`` into a more generate ``check`` command.
- Added pagination support to ``explore`` through ``--page` and ``--page-size`` options.
- Cross-platform documentation with Linux, macOS and Windows PowerShell examples.
- Improved handling of duplicate bank transaction updates.
- Better rate limiting and pagination handling.
- Switched to decimal handling for JSON floats.
- Fixed typos in ``expired_at``/``expires_as`` naming.
- Removed flatten functionality entirely; it's not possible to do sensibly and generically.

0.2.0 (2025-05-17)
------------------

Initial functionality:

- Implemented ``login``, ``explore``, ``export`` and ``tenants`` commands.
- Implemented ``journals`` command with ``flatten`` and ``check`` sub-commands.

0.1.0 (2025-04-10)
------------------

Placeholder release with functional continuous integration.
