const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
    await page.goto('/');
    await page.evaluate(async () => {
        window.languageModule = await import('/static/js/language-preference.js');
        document.body.innerHTML = '<form><input name="name" value="Brood"><textarea name="note"></textarea><select name="choice"><option>a</option><option>b</option></select><input type="checkbox" name="checked"></form>';
    });
});

test('onopgeslagen invoer blokkeert zonder write of veldverlies', async ({ page }) => {
    const result = await page.evaluate(async () => {
        const guard = window.languageModule.createFormGuard(document.querySelector('form'));
        let writes = 0;
        const controller = window.languageModule.createLanguagePreference({language:'nl', isBlocked:guard.isBlocked, save:async () => { writes++; return {language:'fr'}; }});
        document.querySelector('input').value = 'Desembrood';
        const state = await controller.choose('fr');
        return {state, writes, language:controller.language, value:document.querySelector('input').value};
    });
    expect(result).toEqual({state:'blocked',writes:0,language:'nl',value:'Desembrood'});
});

test('formsnapshot ziet alle succesvolle velden en expliciet opgeslagen toestand', async ({ page }) => {
    const result = await page.evaluate(() => {
        const form = document.querySelector('form');
        const guard = window.languageModule.createFormGuard(form);
        const states = [guard.isBlocked()];
        for(const field of [form.elements.note, form.elements.choice, form.elements.checked]) {
            if(field.type === 'checkbox') field.checked = true; else field.value = field.tagName === 'SELECT' ? 'b' : 'tekst';
            states.push(guard.isBlocked()); guard.markSaved(); states.push(guard.isBlocked());
        }
        return states;
    });
    expect(result).toEqual([false,true,false,true,false,true,false]);
});

test('bestaande dirty en busy blijven bron, onbekende toestand blokkeert', async ({ page }) => {
    const result = await page.evaluate(() => {
        let state = {dirty:false,busy:false};
        const guard = window.languageModule.createStateGuard(() => state);
        const results = [guard()];
        for(const next of [{dirty:true,busy:false},{dirty:false,busy:true},{},null]) { state=next; results.push(guard()); }
        results.push(window.languageModule.createStateGuard(() => { throw Error('unmounted'); })());
        return results;
    });
    expect(result).toEqual([false,true,true,true,true,true]);
});

test('mislukte of afwijkende opslag behoudt taal en kan daarna opnieuw', async ({ page }) => {
    const result = await page.evaluate(async () => {
        const events=[];
        let response;
        const controller=window.languageModule.createLanguagePreference({language:'nl',isBlocked:()=>false,save:async()=>{if(response instanceof Error) throw response;return response;},onState:s=>events.push(s)});
        const outcomes=[];
        for(const value of [new Error('offline'),{language:'en'},null,{language:'fr'}]) {
            response=value;outcomes.push([await controller.choose('fr'),controller.language]);
        }
        return {outcomes,events};
    });
    expect(result.outcomes).toEqual([['error','nl'],['error','nl'],['error','nl'],['saved','fr']]);
    expect(result.events).toEqual(['saving','error','saving','error','saving','error','saving','saved']);
});

test('dubbele aanvragen schrijven één keer; invoer tijdens opslag verhindert wissel', async ({ page }) => {
    const result=await page.evaluate(async()=>{
        let release,dirty=false,writes=0;
        const events=[];
        const controller=window.languageModule.createLanguagePreference({language:'nl',isBlocked:()=>dirty,save:()=>{writes++;return new Promise(resolve=>{release=resolve;});},onState:s=>events.push(s)});
        const first=controller.choose('de');
        const second=await controller.choose('fr');
        dirty=true;release({language:'de'});
        return {first:await first,second,writes,language:controller.language,events};
    });
    expect(result).toEqual({first:'blocked',second:'saving',writes:1,language:'nl',events:['saving','blocked']});
});

test('dispose negeert late resultaten en start geen nieuwe opslag', async ({ page }) => {
    const result=await page.evaluate(async()=>{
        let release,writes=0;const events=[];
        const controller=window.languageModule.createLanguagePreference({language:'nl',isBlocked:()=>false,save:()=>{writes++;return new Promise(resolve=>{release=resolve;});},onState:s=>events.push(s)});
        const first=controller.choose('de');controller.dispose();release({language:'de'});
        return {first:await first,second:await controller.choose('fr'),writes,events,language:controller.language};
    });
    expect(result).toEqual({first:'disposed',second:'disposed',writes:1,events:['saving'],language:'nl'});
});

test('gelijke en ongeldige taal schrijven niets; ontbrekende guard wordt geweigerd', async ({ page }) => {
    const result=await page.evaluate(async()=>{
        let writes=0,rejected=false;
        try { window.languageModule.createLanguagePreference({language:'nl',save:()=>{}}); } catch(e) {rejected=true;}
        const controller=window.languageModule.createLanguagePreference({language:'nl',isBlocked:()=>false,save:async()=>{writes++;}});
        return {same:await controller.choose('nl'),invalid:await controller.choose('es'),writes,rejected};
    });
    expect(result).toEqual({same:'idle',invalid:'error',writes:0,rejected:true});
});

test('ander bestand met dezelfde naam en metadata blijft onopgeslagen', async ({ page }) => {
    const result = await page.evaluate(() => {
        const form = document.querySelector('form');
        const input = document.createElement('input'); input.type='file'; input.name='photo'; form.append(input);
        function set(content) {
            const data = new DataTransfer(); data.items.add(new File([content], 'photo.txt', {lastModified:1})); input.files=data.files;
        }
        set('aaa'); const guard=window.languageModule.createFormGuard(form);
        const initial=guard.isBlocked(); set('bbb'); const changed=guard.isBlocked();
        guard.markSaved(); return [initial,changed,guard.isBlocked()];
    });
    expect(result).toEqual([false,true,false]);
});

test('na uitgestelde of onzekere opslag kan de zichtbare taal opnieuw worden bevestigd', async ({ page }) => {
    const result=await page.evaluate(async()=>{
        const results=[];
        for(const uncertain of [false,true]) {
            let dirty=false,writes=0;
            const controller=window.languageModule.createLanguagePreference({language:'nl',isBlocked:()=>dirty,save:async language=>{
                writes++;
                if(writes===1) {dirty=true;if(uncertain) throw Error('connection_lost');}
                return {language};
            }});
            await controller.choose('de');dirty=false;
            results.push([await controller.choose('nl'),controller.language,writes]);
        }
        return results;
    });
    expect(result).toEqual([['saved','nl',2],['saved','nl',2]]);
});
