const { BASE_URL } = require('../helpers/selectors');
const { navigateTo, waitForNetworkIdle } = require('../helpers/wait');
const {
  hasNavBar,
  getNavButtonFlags,
  clickNavButton,
  pageReadyState,
  hasBodyContent,
} = require('../helpers/pageActions');

describe('Navigation & Routing', () => {
  describe('Navbar Links', () => {
    beforeAll(async () => {
      await navigateTo(page, BASE_URL);
      await waitForNetworkIdle(page);
    });

    it('should display navigation bar', async () => {
      expect(await hasNavBar(page)).toBe(true);
    });

    it('should show all navigation buttons', async () => {
      const navButtons = await getNavButtonFlags(page);
      expect(navButtons.hasDataStore).toBe(true);
      expect(navButtons.hasGroundTruth).toBe(true);
      expect(navButtons.hasEvalStudio).toBe(true);
      expect(navButtons.hasReport).toBe(true);
    });

    it('should navigate to DataStudio (home)', async () => {
      await navigateTo(page, BASE_URL);
      await waitForNetworkIdle(page);
      const url = page.url();
      expect(url).toContain('localhost:8004');
    });

    it('should navigate to Ground Truth via nav button', async () => {
      await clickNavButton(page, 'Ground Truth');
      await waitForNetworkIdle(page).catch(() => {});
      await new Promise((r) => setTimeout(r, 1000));
      expect(page.url()).toContain('ground-truth');
    });

    it('should navigate to Eval Studio via nav button', async () => {
      await clickNavButton(page, 'Eval Studio');
      await waitForNetworkIdle(page).catch(() => {});
      await new Promise((r) => setTimeout(r, 1000));
      expect(page.url()).toContain('eval-studio');
    });

    it('should navigate to Report via nav button', async () => {
      await clickNavButton(page, 'Report', { exact: true });
      await waitForNetworkIdle(page).catch(() => {});
      await new Promise((r) => setTimeout(r, 1000));
      expect(page.url()).toContain('report');
    });
  });

  describe('Direct URL Access (SPA Routing)', () => {
    it('should load / directly', async () => {
      await navigateTo(page, BASE_URL);
      expect(await pageReadyState(page)).toBe('complete');
    });

    it('should load /ground-truth directly', async () => {
      await navigateTo(page, `${BASE_URL}/ground-truth`);
      expect(await pageReadyState(page)).toBe('complete');
    });

    it('should load /eval-target-system directly', async () => {
      await navigateTo(page, `${BASE_URL}/eval-target-system`);
      expect(await pageReadyState(page)).toBe('complete');
    });

    it('should load /eval-studio directly', async () => {
      await navigateTo(page, `${BASE_URL}/eval-studio`);
      expect(await pageReadyState(page)).toBe('complete');
    });

    it('should load /report directly', async () => {
      await navigateTo(page, `${BASE_URL}/report`);
      expect(await pageReadyState(page)).toBe('complete');
    });
  });

  describe('Unknown Routes', () => {
    it('should handle unknown routes gracefully (SPA fallback)', async () => {
      await navigateTo(page, `${BASE_URL}/nonexistent-page-xyz`);
      expect(await pageReadyState(page)).toBe('complete');
      expect(await hasBodyContent(page)).toBe(true);
    });

    it('should handle deeply nested unknown routes', async () => {
      await navigateTo(page, `${BASE_URL}/a/b/c/d/e`);
      expect(await pageReadyState(page)).toBe('complete');
    });
  });
});
