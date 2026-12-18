# Contributing

Thanks for helping. Issues and pull requests are welcome, in English or Arabic.

1. Open an issue first for anything larger than a small fix, so the approach can be agreed.
2. Set up the development environment as in the README ("Development").
3. Keep the rules the code already follows:
   - Money is `Decimal` in the backend and travels as decimal strings; never floats.
   - Accounting changes come with tests showing the figures still add up to the cent.
   - Schema changes go through a new Alembic migration (never edit an applied one).
   - The UI is Arabic (RTL) first with English; add both texts, with Western digits.
   - Nothing may assume one owner's setup: any number of partners, any timezone, any currency.
4. Before opening the pull request, run:
   ```bash
   cd backend && pytest && ruff check app tests migrations
   cd frontend && npx tsc -b --noEmit && npm test && npm run build
   python3 -m unittest deploy/native/test_gpu_agent.py
   ```
   Backend tests need PostgreSQL (`TEST_DATABASE_URL`); check the summary shows `0 skipped`.
5. Never commit secrets, real wallet addresses, host names or IP addresses: use placeholders.

By contributing you agree that your work is released under the [MIT License](LICENSE).
