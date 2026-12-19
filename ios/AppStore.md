# App Store listing (draft)

Text to paste into App Store Connect. Limits are Apple's: name 30 characters, subtitle 30,
promotional text 170, keywords 100.

## Name

    DMXPi

If it is taken: `DMXPi Light Control`.

## Subtitle

    Stage lights from your phone

## Category

Primary: Utilities. Secondary: Music.

## Promotional text

    Run a small rig of DMX lights from your phone over Bluetooth. No lighting desk, no laptop, and no Wi-Fi needed.

## Description

    DMXPi is the remote for a DMXPi light controller: a Raspberry Pi with a USB DMX adapter that you build yourself from the free, open source project.

    Plug the controller in, open the app, and pick a colour or a scene. The app finds the controller over Bluetooth, so it works in a hall, a field, or anywhere the network is not yours.

    WHAT YOU CAN DO
    • Set a colour for every light, or each light on its own, with red, green, blue, lime, amber and UV
    • Play 27 built-in scenes, from soft ambient washes to party chases and spooky looks, and add more from the scene library
    • Let the lights follow the music with a small USB microphone on the controller
    • Fire a fog machine on demand, on a timer, or when a scene calls for it
    • Choose your lights from a library of hundreds of fixtures, and mix different kinds in one rig
    • Put the controller on Wi-Fi, rename it, and lock it with a PIN
    • Keep the controller up to date: the app installs new controller software over Bluetooth

    NO CONTROLLER YET?
    Tap "Try it without a controller" to explore the whole app with a pretend rig.

    WHAT YOU NEED
    • A Raspberry Pi 3 Model B and an Enttec Open DMX USB adapter
    • The free DMXPi software, with instructions, at wtfisthismat.com/dmxpi
    • DMX lights with fixed colour mixing. Moving heads and lasers are not supported.

    DMXPi collects no data. There are no accounts, no ads and no tracking.

    Some scenes flash or strobe. If you or anyone nearby is sensitive to flashing light, do not use the strobe control or the faster party scenes.

    DMXPi is an independent project. It is not affiliated with or endorsed by Raspberry Pi Ltd or Enttec.

## Keywords

    dmx,lighting,stage,lights,par,led,party,dj,controller,raspberry,fog,strobe,halloween,scene,disco

## URLs

- Support: https://github.com/mnantel/dmxpi
- Marketing: https://wtfisthismat.com/dmxpi/
- Privacy policy: https://wtfisthismat.com/dmxpi/privacy.html

## App privacy

Data collection: **No, we do not collect data from this app.**

## Age rating

Answer "None" to every content question. Expected rating: 4+.

## Price

Free, all countries.

## Notes for the reviewer (App Review Information)

    This app controls a hardware accessory: a Raspberry Pi based DMX stage lighting controller that the user builds from our open source project (https://github.com/mnantel/dmxpi). It talks to the controller over Bluetooth LE.

    TO REVIEW WITHOUT THE HARDWARE: on the first screen ("Looking for controllers…"), tap "Try it without a controller". This opens a built-in demo with four pretend lights, a fog machine and a microphone. Colours, brightness, scenes, the fixture and scene libraries, fog and Wi-Fi setup all respond. A card at the top labels it as a demo, with an Exit button.

    A video of the app driving real lights: <ADD LINK>

    Why this is an app and not a website: it uses Core Bluetooth to find and control the controller with no network at all, sets up the controller's Wi-Fi, and delivers controller software updates over Bluetooth.

    About updates: the app carries a signed software package for the controller (a separate device) and can send it over Bluetooth. This updates the accessory only. The app does not download or run any code that changes the app itself.

    No sign-in is needed and no data is collected.

Sign-in required: No. Contact details: yours.

## Still to do before submitting

- [ ] Film a short video of the app with real lights; put its link in the reviewer notes
- [ ] Screenshots: iPhone 6.9-inch (1320 x 2868), at least three
- [ ] Archive and upload from Xcode, test through TestFlight on a real phone
