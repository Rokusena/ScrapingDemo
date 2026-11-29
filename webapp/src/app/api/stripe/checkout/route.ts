import { NextResponse } from 'next/server'
import { stripe } from '@/lib/stripe'
import { createClient } from '@/lib/supabase/server'

export async function POST() {
  // Payments are switched off while the app is free. Set PAYMENTS_ENABLED=true
  // in Vercel (and restore the UI CTAs) to bring Stripe checkout back.
  if (process.env.PAYMENTS_ENABLED !== 'true') {
    return NextResponse.json({ error: 'Mokėjimai išjungti — paslauga šiuo metu nemokama.' }, { status: 410 })
  }

  const supabase = await createClient()
  const {
    data: { user },
  } = await supabase.auth.getUser()

  if (!user) {
    return NextResponse.json({ error: 'Neprisijungęs' }, { status: 401 })
  }

  // Retrieve existing stripe_customer_id if present
  const { data: profile } = await supabase
    .from('profiles')
    .select('stripe_customer_id, email')
    .eq('id', user.id)
    .single()

  let customerId = profile?.stripe_customer_id ?? undefined

  if (!customerId) {
    const customer = await stripe.customers.create({
      email: profile?.email ?? user.email,
      metadata: { supabase_user_id: user.id },
    })
    customerId = customer.id
  }

  const session = await stripe.checkout.sessions.create({
    mode: 'subscription',
    customer: customerId,
    payment_method_types: ['card'],
    line_items: [
      {
        price: process.env.STRIPE_PRICE_ID!,
        quantity: 1,
      },
    ],
    metadata: { user_id: user.id },
    success_url: `${process.env.NEXT_PUBLIC_APP_URL?.replace(/\/$/, '')}/dashboard?success=true`,
    cancel_url: `${process.env.NEXT_PUBLIC_APP_URL?.replace(/\/$/, '')}/dashboard`,
  })

  return NextResponse.json({ url: session.url })
}
