import { randomUUID } from 'node:crypto'
import { expect, test, type APIRequestContext } from '@playwright/test'

async function register(api: APIRequestContext, origin: string, email: string, language: 'en' | 'pl') {
  const csrfResponse = await api.get(`${origin}/api/auth/csrf`)
  const csrfToken = (await csrfResponse.json()).csrf_token as string
  const response = await api.post(`${origin}/api/auth/register`, {
    data: { name: 'Exchange member', email, password: 'correct horse battery staple', language },
    headers: { Origin: origin, 'X-CSRF-Token': csrfToken },
  })
  expect(response.status(), await response.text()).toBe(201)
  return (await response.json()).csrf_token as string
}

async function postJson(api: APIRequestContext, origin: string, path: string, csrfToken: string, data: object) {
  const response = await api.post(`${origin}/api${path}`, {
    data,
    headers: { Origin: origin, 'X-CSRF-Token': csrfToken },
  })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json()
}

for (const language of ['en', 'pl'] as const) {
  test(`owner manages prioritized gifts in ${language}`, async ({ page }) => {
    const copy = language === 'en' ? {
      signup: 'Create account', events: 'Events', wishlist: 'Wishlist', add: 'Add a gift', giftName: 'Gift name', save: 'Save gift',
      unknown: 'Price unknown', moveUp: 'Move up', edit: 'Edit gift', remove: 'Delete gift',
    } : {
      signup: 'Utwórz konto', events: 'Wydarzenia', wishlist: 'Lista życzeń', add: 'Dodaj prezent', giftName: 'Nazwa prezentu',
      save: 'Zapisz prezent', unknown: 'Nieznana cena', moveUp: 'Przenieś wyżej', edit: 'Edytuj prezent',
      remove: 'Usuń prezent',
    }
    await page.goto('/register')
    const languageSwitch = page.getByRole('switch')
    if (await languageSwitch.getAttribute('aria-checked') !== String(language === 'en')) await languageSwitch.click()
    await page.locator('input[name="name"]').fill('Wishlist owner')
    await page.locator('input[name="email"]').fill(`wishlist-${randomUUID()}@example.com`)
    await page.locator('input[name="password"]').fill('correct horse battery staple')
    await page.getByRole('button', { name: copy.signup }).click()
    await expect(page.getByRole('heading', { name: copy.events, exact: true })).toBeVisible()
    await page.getByRole('link', { name: copy.wishlist, exact: true }).click()
    await expect(page.getByRole('heading', { name: copy.wishlist, exact: true })).toBeVisible()

    await page.getByRole('button', { name: copy.add }).click()
    await page.locator('input[name="gift_name"]').fill('First idea')
    await page.getByRole('button', { name: copy.save }).click()
    await expect(page.getByText(copy.unknown)).toBeVisible()

    await page.getByRole('button', { name: copy.add }).click()
    await page.locator('input[name="gift_name"]').fill('Second idea')
    await page.locator('input[name="gift_price"]').fill('45.50')
    await page.locator('select[name="gift_currency"]').selectOption('PLN')
    await page.getByRole('button', { name: copy.save }).click()
    await expect.poll(() => page.locator('.wishlist-gift strong').allTextContents()).toEqual(['First idea', 'Second idea'])

    await page.getByRole('button', { name: `${copy.moveUp} Second idea` }).click()
    await expect.poll(() => page.locator('.wishlist-gift strong').allTextContents()).toEqual(['Second idea', 'First idea'])
    await page.getByRole('button', { name: `${copy.edit} Second idea` }).click()
    await page.locator('input[name="gift_name"]').fill('Updated idea')
    await page.getByRole('button', { name: copy.save }).click()
    await expect(page.getByText('Updated idea')).toBeVisible()

    page.once('dialog', (dialog) => dialog.accept())
    await page.getByRole('button', { name: `${copy.remove} First idea` }).click()
    await expect(page.getByText('First idea')).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: test.info().outputPath(`wishlist-${language}.png`), fullPage: true })
  })
}

for (const language of ['en', 'pl'] as const) {
  test(`reservations stay anonymous across read-only events in ${language}`, async ({ page, browser }, testInfo) => {
    const origin = `http://127.0.0.1:${process.env.GIVVI_E2E_WEB_PORT || '5173'}`
    const copy = language === 'en' ? {
      available: 'Available', mine: 'Reserved by you', reserved: 'Reserved',
      reserve: 'Reserve', cancel: 'Cancel reservation', conflict: 'already reserved',
    } : {
      available: 'Dostępny', mine: 'Zarezerwowany przez Ciebie', reserved: 'Zarezerwowany',
      reserve: 'Zarezerwuj', cancel: 'Anuluj rezerwację', conflict: 'już zarezerwowany',
    }
    const ownerCsrf = await register(page.request, origin, `reservation-owner-${randomUUID()}@example.com`, language)
    const gift = await postJson(page.request, origin, '/wishlist/gifts', ownerCsrf, { name: 'A very thoughtful gift' })
    const mobile = testInfo.project.name === 'mobile'
    const contextOptions = { viewport: page.viewportSize() ?? undefined, isMobile: mobile, hasTouch: mobile }
    const viewerContext = await browser.newContext(contextOptions)
    const otherContext = await browser.newContext(contextOptions)
    try {
      const viewerApi = viewerContext.request
      const otherApi = otherContext.request
      const viewerCsrf = await register(viewerApi, origin, `reservation-viewer-${randomUUID()}@example.com`, language)
      const otherCsrf = await register(otherApi, origin, `reservation-other-${randomUUID()}@example.com`, language)
      const events: { id: string; ownerEntry: string; snapshot: unknown }[] = []
      for (const state of ['archive', 'cancel']) {
        const event = await postJson(page.request, origin, '/events', ownerCsrf, {
          name: `Reservation ${state}`, exchange_date: '2026-12-20', time_zone: 'UTC',
        })
        const id = event.event.id as string
        const entries: string[] = []
        for (const name of ['Owner', 'Viewer', 'Other']) {
          const entry = await postJson(page.request, origin, `/events/${id}/participants`, ownerCsrf, { name })
          entries.push(entry.participant.id as string)
        }
        const invitation = await postJson(page.request, origin, `/events/${id}/invite-link`, ownerCsrf, {})
        const token = new URL(invitation.link as string).hash.slice('#token='.length)
        for (const [api, csrf, participant] of [
          [page.request, ownerCsrf, entries[0]],
          [viewerApi, viewerCsrf, entries[1]],
          [otherApi, otherCsrf, entries[2]],
        ] as const) {
          await postJson(api, origin, `/events/${id}/claim`, csrf, { participant_id: participant, token })
        }
        await postJson(page.request, origin, `/events/${id}/${state}`, ownerCsrf, {})
        const snapshot = await (await page.request.get(`${origin}/api/events/${id}`)).json()
        events.push({ id, ownerEntry: entries[0], snapshot })
      }

      const wishlist = (index: number) => `/events/${events[index].id}/participants/${events[index].ownerEntry}/wishlist`
      const viewerPage = await viewerContext.newPage()
      const otherPage = await otherContext.newPage()
      await viewerPage.goto(wishlist(0))
      await otherPage.goto(wishlist(1))
      await expect(viewerPage.locator('.reservation-status')).toHaveText(copy.available)
      await expect(otherPage.locator('.reservation-status')).toHaveText(copy.available)

      await otherPage.route('**/reservation', async (route) => {
        await postJson(viewerApi, origin, `${wishlist(0)}/gifts/${gift.gift.id}/reservation`, viewerCsrf, {})
        await route.continue()
      }, { times: 1 })
      await otherPage.getByRole('button', { name: `${copy.reserve} A very thoughtful gift` }).click()
      await expect(otherPage.getByRole('alert')).toContainText(copy.conflict)
      await expect(otherPage.locator('.reservation-status')).toHaveText(copy.reserved)
      await expect(otherPage.locator('.reservation-controls button')).toHaveCount(0)

      await viewerPage.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
      await expect(viewerPage.locator('.reservation-status')).toHaveText(copy.mine)
      await viewerPage.goto(wishlist(1))
      const cancel = viewerPage.getByRole('button', { name: `${copy.cancel} A very thoughtful gift` })
      await cancel.focus()
      await viewerPage.keyboard.press('Enter')
      await expect(viewerPage.locator('.reservation-status')).toHaveText(copy.available)
      const reserve = viewerPage.getByRole('button', { name: `${copy.reserve} A very thoughtful gift` })
      await reserve.focus()
      await viewerPage.keyboard.press('Enter')
      await expect(viewerPage.locator('.reservation-status')).toHaveText(copy.mine)

      await page.goto(wishlist(1))
      await expect(page.getByText('A very thoughtful gift')).toBeVisible()
      await expect(page.locator('.reservation-controls')).toHaveCount(0)
      await page.goto('/wishlist')
      await expect(page.locator('.reservation-controls')).toHaveCount(0)
      const ownerPayload = await (await page.request.get(`${origin}/api/wishlist`)).json()
      expect(ownerPayload.gifts[0]).not.toHaveProperty('reservation')
      for (const event of events) {
        const current = await (await page.request.get(`${origin}/api/events/${event.id}`)).json()
        expect(current).toEqual(event.snapshot)
      }
      for (const browserPage of [page, viewerPage, otherPage]) {
        expect(await browserPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      }
    } finally {
      await viewerContext.close()
      await otherContext.close()
    }
  })
}

for (const language of ['en', 'pl'] as const) {
  test(`event member views another participant wishlist in ${language}`, async ({ page, browser }) => {
    const origin = `http://127.0.0.1:${process.env.GIVVI_E2E_WEB_PORT || '5173'}`
    const copy = language === 'en' ? {
      signupLanguage: 'en', viewWishlist: 'View wishlist', overBudget: 'Over event budget', back: 'Back to event',
    } : {
      signupLanguage: 'pl', viewWishlist: 'Zobacz listę życzeń', overBudget: 'Powyżej budżetu wydarzenia', back: 'Wróć do wydarzenia',
    }
    const adminEmail = `wishlist-admin-${randomUUID()}@example.com`
    const viewerEmail = `wishlist-viewer-${randomUUID()}@example.com`
    const adminCsrf = await register(page.request, origin, adminEmail, language)
    await postJson(page.request, origin, '/wishlist/gifts', adminCsrf, { name: 'Admin gift' })
    const eventResponse = await postJson(page.request, origin, '/events', adminCsrf, {
      name: 'Winter exchange', exchange_date: '2026-12-20', time_zone: 'UTC', currency: 'EUR', budget: '25.00',
    })
    const eventId = eventResponse.event.id as string
    const adminEntry = await postJson(page.request, origin, `/events/${eventId}/participants`, adminCsrf, { name: 'Admin' })
    const viewerEntry = await postJson(page.request, origin, `/events/${eventId}/participants`, adminCsrf, { name: 'Viewer' })
    const invite = await postJson(page.request, origin, `/events/${eventId}/invite-link`, adminCsrf, {})
    const token = new URL(invite.link as string).hash.slice('#token='.length)
    await postJson(page.request, origin, `/events/${eventId}/claim`, adminCsrf, {
      participant_id: adminEntry.participant.id, token,
    })

    const viewerContext = await browser.newContext()
    const viewerApi = viewerContext.request
    try {
      const viewerCsrf = await register(viewerApi, origin, viewerEmail, language)
      await postJson(viewerApi, origin, '/wishlist/gifts', viewerCsrf, {
        name: 'Over-budget idea', price: '30.00', currency: 'EUR',
      })
      await postJson(viewerApi, origin, `/events/${eventId}/claim`, viewerCsrf, {
        participant_id: viewerEntry.participant.id, token,
      })

      await page.goto(`/events/${eventId}`)
      await expect(page.getByRole('heading', { name: 'Winter exchange' })).toBeVisible()
      await page.getByRole('link', { name: `${copy.viewWishlist} Viewer` }).click()
      await expect(page.getByRole('heading', { name: 'Viewer' })).toBeVisible()
      await expect(page.getByText('Over-budget idea')).toBeVisible()
      await expect(page.getByText(copy.overBudget)).toBeVisible()
      await expect(page.getByRole('button', { name: 'Add a gift' })).toHaveCount(0)
      await expect(page.getByRole('link', { name: copy.back })).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      await page.screenshot({ path: test.info().outputPath(`event-wishlist-${language}.png`), fullPage: true })
    } finally {
      await viewerContext.close()
    }
  })
}